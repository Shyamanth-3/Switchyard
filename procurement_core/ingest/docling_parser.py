"""Docling: scanned pages (OCR), Word and HTML files, and page-level second opinions."""

import functools
import threading
from importlib.metadata import version
from pathlib import Path

import pymupdf

from procurement_core.schemas.common import BBox
from procurement_core.schemas.documents import (
    ParsedDocument,
    ParsedPage,
    ParsedTable,
    TableCell,
    TextBlock,
)

from . import cache, csi
from .normalize import normalize_text, strip_footnotes, strip_marks

DOCLING_VERSION = version("docling")
SECOND_OPINION_CONFIG = cache.config_hash(
    {"parser": f"docling{DOCLING_VERSION}", "tables": "accurate", "ocr": False, "rules": 3}
)
# ponytail: one lock, so one parse at a time; PyMuPDF and Docling are not thread-safe.
LOCK = threading.RLock()
FLOW_TIMEOUT_SECONDS = 180
_converters: dict[bool, object] = {}


def get_converter(ocr: bool = False):
    """Load Docling's models at most once per process."""
    with LOCK:
        if ocr not in _converters:
            # Imported here because loading Docling takes seconds and digital PDFs never need it.
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import (
                PdfPipelineOptions,
                RapidOcrOptions,
                TableFormerMode,
                TableStructureOptions,
            )
            from docling.datamodel.settings import settings
            from docling.document_converter import DocumentConverter, PdfFormatOption

            models = Path(settings.cache_dir) / "models"
            found = models.is_dir() and (not ocr or (models / "RapidOcr").is_dir())
            options = PdfPipelineOptions(
                # Without a RapidOcr folder, use the OCR models shipped in the rapidocr package.
                artifacts_path=models if found else None,
                do_ocr=ocr,
                table_structure_options=TableStructureOptions(mode=TableFormerMode.ACCURATE),
            )
            if ocr:
                options.ocr_options = RapidOcrOptions(force_full_page_ocr=True)
            _converters[ocr] = DocumentConverter(
                format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
            )
            _converters[ocr].initialize_pipeline(InputFormat.PDF)
        return _converters[ocr]


def load_models() -> None:
    """Call once at API or MCP server startup."""
    get_converter(False)
    get_converter(True)


def _box(bbox, height: float) -> BBox:
    b = bbox.to_top_left_origin(height)
    return BBox(x0=min(b.l, b.r), y0=min(b.t, b.b), x1=max(b.l, b.r), y1=max(b.t, b.b))


def _table(table, table_id: str, page: int | None, height: float, known) -> ParsedTable:
    cells = []
    for c in table.data.table_cells:
        text, marks = strip_marks(c.text, known)
        cells.append(
            TableCell(
                row=c.start_row_offset_idx,
                col=c.start_col_offset_idx,
                row_span=max(1, c.end_row_offset_idx - c.start_row_offset_idx),
                col_span=max(1, c.end_col_offset_idx - c.start_col_offset_idx),
                text=text,
                is_header=c.column_header,
                bbox=_box(c.bbox, height) if c.bbox and page else None,
                footnote_markers=marks,
            )
        )
    box = _box(table.prov[0].bbox, height) if page and table.prov else None
    return ParsedTable(table_id=table_id, page=page, cells=cells, bbox=box)


def _page_items(result, number: int):
    """Docling's text and table items on one page, in reading order."""
    for item, _level in result.document.iterate_items():
        if item.prov and item.prov[0].page_no == number:
            yield item


def convert_page(path: Path, number: int, ocr: bool, known=()) -> ParsedPage:
    """Parse one PDF page. Blocks have no paragraph_index; the caller numbers them."""
    with LOCK:
        result = get_converter(ocr).convert(path, page_range=(number, number))
    size = result.document.pages[number].size
    blocks, tables, texts = [], [], []
    for item in _page_items(result, number):
        if hasattr(item, "data") and hasattr(item.data, "table_cells"):
            table = _table(item, f"p{number}-t{len(tables)}", number, size.height, known)
            tables.append(table)
            rows: dict[int, list[str]] = {}
            for c in sorted(table.cells, key=lambda c: (c.row, c.col)):
                rows.setdefault(c.row, []).append(c.text)
            texts += [" ".join(r) for r in rows.values()]
        elif text := getattr(item, "text", "").strip():
            text, marks = strip_marks(text, known)
            texts.append(text)
            blocks.append(
                TextBlock(
                    block_id=f"p{number}-b{len(blocks)}",
                    page=number,
                    text=text,
                    bbox=_box(item.prov[0].bbox, size.height),
                    label=item.label.value,
                    footnote_markers=marks,
                )
            )
    return ParsedPage(
        page=number,
        normalized_text=normalize_text("\n".join(texts)),
        width=size.width,
        height=size.height,
        used_ocr=ocr,
        readable=bool(texts),
        blocks=blocks,
        tables=tables,
    )


def second_opinion(path: Path, page: int) -> ParsedPage:
    """Read one page with Docling's accurate mode, cached by (sha256, page, config).

    The compliance pipeline calls this only for pages that hold evidence for a finding.
    """
    from .pdf_parser import raised_marks

    sha256 = cache.file_sha256(Path(path).read_bytes())
    with LOCK:
        if cached := cache.load_page(sha256, page, SECOND_OPINION_CONFIG):
            return cached
        with pymupdf.open(path) as pdf:
            known = [(m.prefix, m.text) for m in raised_marks(pdf[page - 1])]
        parsed = convert_page(Path(path), page, ocr=False, known=known)
        cache.save_page(sha256, parsed, SECOND_OPINION_CONFIG)
        return parsed


@functools.cache
def flow_converter():
    """Word and HTML need none of the PDF models, so this loads and downloads nothing."""
    from docling.datamodel.base_models import InputFormat
    from docling.document_converter import DocumentConverter

    return DocumentConverter(allowed_formats=[InputFormat.DOCX, InputFormat.HTML])


def convert_flow(path: Path):
    """Convert a Word or HTML file, or raise TimeoutError after FLOW_TIMEOUT_SECONDS."""
    out = {}

    def work():
        try:
            out["result"] = flow_converter().convert(path)
        except Exception as error:
            out["error"] = error

    # ponytail: a stuck thread cannot be killed; it is a daemon, so it never blocks exit.
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(FLOW_TIMEOUT_SECONDS)
    if worker.is_alive():
        raise TimeoutError(f"Word/HTML parsing took longer than {FLOW_TIMEOUT_SECONDS} s")
    if "error" in out:
        raise out["error"]
    return out["result"]


def parse_flow(path: Path, sha256: str, spec: bool, parser_version: str, config: str):
    """Parse a Word or HTML file, which has no pages."""
    result = convert_flow(path)
    lines, tables = [], []
    for item, _level in result.document.iterate_items():
        if hasattr(item, "data") and hasattr(item.data, "table_cells"):
            tables.append(_table(item, f"t{len(tables)}", None, 0, ()))
        elif text := getattr(item, "text", "").strip():
            lines.append((text, item.label.value))
    if spec:
        rows = [csi.Line(part) for text, _ in lines for part in [*text.split("\n"), ""]]
        blocks = csi.build_blocks(csi.remove_notes(rows))
    else:
        blocks, path_now = [], None
        for i, (text, label) in enumerate(lines):
            if label in ("title", "section_header"):
                path_now, label = text, "heading"
            text, marks = strip_footnotes(text)
            blocks.append(
                TextBlock(
                    block_id=f"b{i}",
                    paragraph_index=i,
                    text=text,
                    label=label,
                    section_path=path_now,
                    footnote_markers=marks,
                )
            )
    return ParsedDocument(
        sha256=sha256,
        parser_version=parser_version,
        parser_config_hash=config,
        blocks=blocks,
        tables=tables,
    )
