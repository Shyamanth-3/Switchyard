"""Digital PDFs with PyMuPDF. Pages with little or no text go to Docling OCR."""

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from procurement_core.schemas.common import BBox, ErrorCode, Warning
from procurement_core.schemas.documents import (
    ParsedDocument,
    ParsedPage,
    ParsedTable,
    TableCell,
    TextBlock,
)

from . import csi, docling_parser
from .normalize import CIRCLED, normalize_text, strip_footnotes, strip_marks
from .tables import is_condition, join_wrapped, link_split_tables, mark_headers

_MARK = re.compile(rf"^[a-z\d*\u2020\u2021{CIRCLED}]$")
_POWER = re.compile(r"[x\u00d7*\u00b7]\s*10$")
_UNIT_END = re.compile(r"(?:^|[\s\d/])[A-Za-z]{1,2}$")  # 'mm' in mm2, 'A' in A2s


@dataclass(frozen=True)
class Mark:
    """A raised footnote mark, and the text it is attached to."""

    text: str
    prefix: str
    box: tuple[float, float, float, float]


def _page_dict(page: pymupdf.Page) -> list[dict]:
    flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    return [b for b in page.get_text("dict", flags=flags)["blocks"] if b.get("lines")]


def _marks(blocks: list[dict]) -> list[Mark]:
    spans = [s for b in blocks for line in b["lines"] for s in line["spans"] if s["text"].strip()]
    marks = []
    for s in spans:
        text = s["text"].strip()
        if not s["flags"] & pymupdf.TEXT_FONT_SUPERSCRIPT or not _MARK.match(text):
            continue
        x0, y0, _, y1 = s["bbox"]
        base = next(
            (
                o
                for o in spans
                if o is not s
                and abs(o["bbox"][2] - x0) < 3
                and o["bbox"][1] < y1
                and o["bbox"][3] > y0
            ),
            None,
        )
        if base is None:
            continue  # nothing to its left: this is the footnote itself
        before = base["text"].rstrip()
        if text.isdigit() and (_POWER.search(before) or _UNIT_END.search(before)):
            continue  # an exponent
        marks.append(Mark(text, before.split()[-1], tuple(s["bbox"])))
    return marks


def raised_marks(page: pymupdf.Page) -> list[Mark]:
    """Footnote marks on a page, found by their raised font."""
    return _marks(_page_dict(page))


def _lines(block: dict, marks: list[Mark], page: int) -> list[csi.Line]:
    drop = {m.box for m in marks}
    out: list[csi.Line] = []
    for line in block["lines"]:
        spans = [s for s in line["spans"] if tuple(s["bbox"]) not in drop]
        found = [s["text"].strip() for s in line["spans"] if tuple(s["bbox"]) in drop]
        text, more = strip_footnotes("".join(s["text"] for s in spans))
        x0, y0, x1, y1 = line["bbox"]
        prev = out[-1] if out else None
        if prev and prev.bbox and abs(prev.bbox.y0 - y0) < 2 and prev.bbox.x1 <= x0 + 1:
            # One printed line that PyMuPDF split, such as a paragraph number and its title.
            gap = "   " if x0 - prev.bbox.x1 > 2 else ""
            prev.text += gap + text
            prev.bbox = csi.union([prev.bbox, BBox(x0=x0, y0=y0, x1=x1, y1=y1)])
            prev.markers += (*found, *more)
            continue
        out.append(csi.Line(text, page, BBox(x0=x0, y0=y0, x1=x1, y1=y1), (*found, *more)))
    return out


def _inside(box, outer) -> bool:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return outer[0] <= x <= outer[2] and outer[1] <= y <= outer[3]


def _tup(box: BBox) -> tuple[float, float, float, float]:
    return box.x0, box.y0, box.x1, box.y1


def _tables(page: pymupdf.Page, number: int, marks: list[Mark]) -> list[ParsedTable]:
    tables, rules = [], horizontal_rules(page)
    for found in page.find_tables().tables:
        texts = found.extract()
        grid = [row.cells for row in found.rows]
        boxes = [c for row in grid for c in row if c]
        xs, ys = sorted({round(b[0]) for b in boxes}), sorted({round(b[1]) for b in boxes})
        cells = []
        for r, row in enumerate(grid):
            for c, box in enumerate(row):
                if not box:
                    continue  # covered by a merged cell
                near = [(m.prefix, m.text) for m in marks if _inside(m.box, box)]
                text, marked = strip_marks(texts[r][c] or "", near)
                cells.append(
                    TableCell(
                        row=r,
                        col=c,
                        row_span=max(1, sum(box[1] - 2 <= y < box[3] - 2 for y in ys)),
                        col_span=max(1, sum(box[0] - 2 <= x < box[2] - 2 for x in xs)),
                        text=text,
                        bbox=BBox(x0=box[0], y0=box[1], x1=box[2], y1=box[3]),
                        footnote_markers=marked,
                    )
                )
        cells = [part for c in cells for part in _split_conditions(page, c, cells)]
        join_wrapped(cells, rules)
        mark_headers(cells)
        x0, y0, x1, y1 = found.bbox
        tables.append(
            ParsedTable(
                table_id=f"p{number}-t{len(tables)}",
                page=number,
                cells=cells,
                bbox=BBox(x0=x0, y0=y0, x1=x1, y1=y1),
            )
        )
    return tables


def _split_conditions(page: pymupdf.Page, cell: TableCell, cells: list[TableCell]):
    """Give each row its own lines when one condition cell spans several rows.

    '254V / 508V / 635V' beside two rows of values becomes '254V, 508V' and '635V', by position.
    """
    if cell.row_span == 1 or cell.col == 0 or not is_condition(cell.text):
        return [cell]
    rows = {}
    for r in range(cell.row, cell.row + cell.row_span):
        edges = [c.bbox for c in cells if c.row == r and c.row_span == 1 and c.bbox]
        if not edges:
            return [cell]
        rows[r] = (min(b.y0 for b in edges), max(b.y1 for b in edges))
    grouped: dict[int, dict[int, list]] = {r: {} for r in rows}
    for word in page.get_text("words", clip=_tup(cell.bbox)):
        middle = (word[1] + word[3]) / 2
        row = next((r for r, (top, end) in rows.items() if top <= middle < end), None)
        if row is None:
            return [cell]
        key = next((y for y in grouped[row] if abs(y - middle) < 3), middle)
        grouped[row].setdefault(key, []).append(word)
    out = []
    for r, (top, end) in rows.items():
        lines = [
            " ".join(w[4] for w in sorted(ws, key=lambda w: w[0]))
            for _, ws in sorted(grouped[r].items())
        ]
        box = BBox(x0=cell.bbox.x0, y0=top, x1=cell.bbox.x1, y1=end)
        out.append(
            cell.model_copy(update={"row": r, "row_span": 1, "text": "\n".join(lines), "bbox": box})
        )
    whole = "".join("".join(c.text.split()) for c in out)
    # If the words do not match the cell exactly, leave it alone.
    return out if whole == "".join(cell.text.split()) else [cell]


def horizontal_rules(page: pymupdf.Page) -> list[tuple[float, float, float]]:
    """Horizontal lines and rectangle edges on a page, as (y, x0, x1)."""
    rules = []
    for drawing in page.get_cdrawings():
        for item in drawing["items"]:
            if item[0] == "l":
                (x0, y0), (x1, y1) = item[1], item[2]
                if abs(y1 - y0) < 2:
                    rules.append((y0, min(x0, x1), max(x0, x1)))
            elif item[0] == "re":
                x0, y0, x1, y1 = item[1]
                rules += [(y0, x0, x1), (y1, x0, x1)]
    return rules


def has_grid(page: pymupdf.Page) -> bool:
    """True if a page has upright ruled lines. Underlines and links are only horizontal."""
    upright = 0
    for drawing in page.get_cdrawings():
        for item in drawing["items"]:
            if item[0] == "l":
                (x0, y0), (x1, y1) = item[1], item[2]
            elif item[0] == "re":
                x0, y0, x1, y1 = item[1]
            else:
                continue
            upright += abs(x1 - x0) < 2 and abs(y1 - y0) > 10
            # A box drawn as one rectangle has two upright sides.
            upright += 2 * (item[0] == "re" and abs(x1 - x0) > 20 and abs(y1 - y0) > 18)
    return upright >= 2


def needs_ocr(page: pymupdf.Page) -> bool:
    """True for a page with little or no text that is not simply blank."""
    count = len("".join(page.get_text().split()))
    area = abs(page.rect) or 1
    pictures = sum(abs(pymupdf.Rect(i["bbox"]) & page.rect) for i in page.get_image_info())
    if count < 20:
        return bool(pictures or page.get_cdrawings())
    return count < 200 and pictures / area > 0.5


def unreadable(number: int, detail: str = "") -> Warning:
    message = f"Page {number} could not be read{': ' + detail if detail else ''}. Check it by hand."
    return Warning(code=ErrorCode.PAGE_UNREADABLE, message=message, page=number)


def _ocr(path: Path, number: int) -> tuple[ParsedPage | None, Warning | None]:
    try:
        return docling_parser.convert_page(path, number, ocr=True), None
    except Exception as error:  # noqa: BLE001 - one bad page must never stop the document
        return None, unreadable(number, f"OCR failed ({type(error).__name__})")


def parse_pdf(
    path: Path, sha256: str, spec: bool, parser_version: str, config: str
) -> tuple[ParsedDocument, list[Warning], bool]:
    """Returns the document, its warnings, and whether it is safe to cache."""
    warnings: list[Warning] = []
    complete = True
    pages: list[ParsedPage] = []
    page_lines: list[list[list[csi.Line]]] = []  # per page, grouped by PDF text block
    sizes: list[Counter] = []
    heading_sizes: list[list[float]] = []
    with pymupdf.open(path) as pdf:
        if pdf.needs_pass:
            raise ValueError("the PDF is password protected")
        for number in range(1, pdf.page_count + 1):
            groups: list[list[csi.Line]] = []
            tops: list[float] = []
            count: Counter = Counter()
            parsed = ParsedPage(page=number, normalized_text="")
            try:
                page = pdf[number - 1]
                parsed.width, parsed.height = page.rect.width, page.rect.height
                ocr = needs_ocr(page)
                raw = _page_dict(page)
                marks = _marks(raw)
                for block in raw:
                    if lines := _lines(block, marks, number):
                        groups.append(lines)
                        spans = [s for x in block["lines"] for s in x["spans"]]
                        level = all(x["dir"][0] > 0.99 for x in block["lines"])
                        # Sideways text, such as a page tab, is never a heading.
                        tops.append(max((s["size"] for s in spans), default=0) if level else 0)
                        for s in spans:
                            count[round(s["size"], 1)] += len(s["text"])
            except Exception as error:  # noqa: BLE001 - a broken page is a warning, not a crash
                warnings.append(unreadable(number, type(error).__name__))
                parsed.readable, complete, ocr = False, False, False
                groups, tops = [], []
            if ocr:
                scanned, warning = _ocr(path, number)
                if scanned and scanned.readable:
                    parsed = scanned
                    groups = [
                        [csi.Line(t, number, b.bbox) for t in b.text.split("\n")]
                        for b in scanned.blocks
                    ]
                    tops = [0.0] * len(groups)
                else:
                    complete = complete and warning is None
                    parsed.readable = bool(groups)
                    warnings.append(warning or unreadable(number))
            elif parsed.readable and (not spec or has_grid(page)):
                try:
                    parsed.tables = _tables(page, number, marks)
                except Exception as error:  # noqa: BLE001
                    complete = False
                    warnings.append(unreadable(number, f"tables failed ({type(error).__name__})"))
            pages.append(parsed)
            page_lines.append(groups)
            sizes.append(count)
            heading_sizes.append(tops)
    if spec:
        _fill_spec(pages, page_lines)
    else:
        _fill_other(pages, page_lines, sum(sizes, Counter()), heading_sizes)
    link_split_tables(pages)
    document = ParsedDocument(
        sha256=sha256, parser_version=parser_version, parser_config_hash=config, pages=pages
    )
    return document, warnings, complete


def _fill_spec(pages: list[ParsedPage], page_lines) -> None:
    every = [line for groups in page_lines for group in groups for line in group]
    kept = csi.remove_notes(every)
    kept_ids = {id(x) for x in kept}
    blocks = csi.build_blocks(kept)
    for parsed in pages:
        here = [x for x in kept if x.page == parsed.page]
        gone = [x for x in every if x.page == parsed.page and id(x) not in kept_ids]
        parsed.blocks = [b for b in blocks if b.page == parsed.page]
        text = "\n".join(x.text for x in here)
        if parsed.used_ocr and parsed.tables:
            # OCR table text is not in the lines.
            text += "\n" + "\n".join(c.text for t in parsed.tables for c in t.cells)
        parsed.normalized_text = normalize_text(text)

        def holds(table: ParsedTable, lines) -> bool:
            return any(x.bbox and _inside(_tup(x.bbox), _tup(table.bbox)) for x in lines)

        parsed.tables = [
            t for t in parsed.tables if not t.bbox or holds(t, here) or not holds(t, gone)
        ]


def _fill_other(pages: list[ParsedPage], page_lines, sizes: Counter, heading_sizes) -> None:
    body = sizes.most_common(1)[0][0] if sizes else 0
    index = 0
    for parsed, groups, tops in zip(pages, page_lines, heading_sizes, strict=True):
        section = None  # restart on each page: a wrong heading is worse than none
        blocks = []
        boxes = [_tup(t.bbox) for t in parsed.tables if t.bbox]
        for group, top in zip(groups, tops, strict=True):
            box = csi.union([x.bbox for x in group if x.bbox])
            text = "\n".join(x.text.strip() for x in group).strip()
            if not text or (box and any(_inside(_tup(box), t) for t in boxes)):
                continue  # table text lives in the table cells
            heading = body and top >= 1.15 * body and len(text) < 100
            if heading:
                section = " ".join(text.split())
            marks = list(dict.fromkeys(m for x in group for m in x.markers))
            blocks.append(
                TextBlock(
                    block_id=f"p{parsed.page}-b{len(blocks)}",
                    page=parsed.page,
                    paragraph_index=index,
                    text=text,
                    bbox=box,
                    section_path=section,
                    label="heading" if heading else "paragraph",
                    footnote_markers=marks,
                )
            )
            index += 1
        if not parsed.used_ocr:
            parsed.normalized_text = normalize_text(
                "\n".join(x.text for group in groups for x in group)
            )
        parsed.blocks = blocks
        for table in parsed.tables:
            above = [
                b
                for b in blocks
                if b.label == "heading" and b.bbox and b.bbox.y1 <= table.bbox.y0 + 20
            ]
            if above:
                table.section_path = max(above, key=lambda b: b.bbox.y1).section_path
