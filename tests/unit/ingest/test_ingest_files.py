import threading
from pathlib import Path

import openpyxl
import pymupdf
import pytest

from procurement_core.config import Settings
from procurement_core.evidence.verify import quote_exists
from procurement_core.ingest import cache, csi, docling_parser, pdf_parser, router
from procurement_core.ingest.crosscheck import find_conflicts
from procurement_core.ingest.tables import (
    cell_values,
    column_headers,
    join_wrapped,
    link_split_tables,
    make_table_ref,
    mark_headers,
    table_pages,
)
from procurement_core.schemas.common import ErrorCode, Evidence
from procurement_core.schemas.documents import (
    DocumentType,
    ParsedDocument,
    ParsedPage,
    ParsedTable,
    TableCell,
)

ROOT = Path(__file__).resolve().parents[3]
UFGS = ROOT / "data/sources/UFGS 26 23 00.pdf"
SIEMENS = ROOT / "data/sources/downloads/s12-switchgear.pdf"


@pytest.fixture(autouse=True)
def temp_cache(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, cache_dir=tmp_path / "cache")
    monkeypatch.setattr(cache, "get_settings", lambda: settings)


def test_ufgs_sections_notes_and_cache(monkeypatch):
    document, warnings, hit = router.parse_document(UFGS, DocumentType.SPEC)
    assert not hit and not warnings and len(document.pages) == 40
    blocks = [b for p in document.pages for b in p.blocks]
    found = {b.section_number for b in blocks if b.label == "heading" and b.section_number}
    with pymupdf.open(UFGS) as pdf:
        toc = [line for i in (0, 1) for line in pdf[i].get_text().splitlines()]
    expected = {h[0] for line in toc if (h := csi.number_heading(line.strip()))}
    assert len(expected) > 60 and found == expected
    for b in blocks:
        if b.section_number:
            assert b.section_path.split(" > ")[-1].startswith(b.section_number + " ")
    assert "NOTE:" not in " ".join(
        [p.normalized_text for p in document.pages] + [b.text for b in blocks]
    )
    rating = next(b for b in blocks if b.text.startswith("c.  Short-circuit current"))
    assert (rating.page, rating.section_number) == (14, "2.2.1")
    ref = {"section_number": "2.2.1", "paragraph_index": rating.paragraph_index}
    evidence = Evidence(
        document_id="d", page=14, paragraph_ref=ref, quote="Short-circuit current rating"
    )
    assert quote_exists(document, evidence)

    monkeypatch.setattr(pdf_parser, "parse_pdf", lambda *a: pytest.fail("cache missed"))
    again, _, hit = router.parse_document(UFGS, DocumentType.SPEC)
    assert hit and again == document
    key = (document.sha256, document.parser_version, document.parser_config_hash)
    assert cache.load(key[0], "other", key[2]) is None
    assert cache.load(key[0], key[1], "other") is None
    for file in (cache.get_settings().cache_dir / "parse").iterdir():
        file.write_text("damaged")
    assert cache.load(*key) is None


@pytest.mark.skipif(not SIEMENS.exists(), reason="run scripts/fetch_sources.py")
def test_siemens_table_page():
    with pymupdf.open(SIEMENS) as pdf:
        marks = pdf_parser.raised_marks(pdf[11])
        tables = pdf_parser._tables(pdf[11], 12, marks)
    big = next(t for t in tables if column_headers(t, 2)[:1] == ["Frame Size III"])
    texts = [c.text for c in big.cells if c.row == 5]
    assert texts[2:8] == ["100", "\u2014", "85", "100", "100", "\u2014"]
    assert {m.text for m in marks} == {"a", "b", "c"}
    assert [c.footnote_markers for c in big.cells if c.row == 5][2:6] == [["b"], [], [], ["c"]]
    first = next(t for t in tables if t is not big)
    assert column_headers(first, 2) == ["Frame Size II", "800", "N"]
    assert next(c.text for c in first.cells if (c.row, c.col) == (3, 5)) == "100\n100\n85"


def scanned(path, text="") -> Path:
    pdf = pymupdf.open()
    page = pdf.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 50))
    pix.clear_with(200)
    page.insert_image(page.rect, pixmap=pix)
    pdf.new_page().insert_text((72, 72), "Digital page says the main bus is 65 kA.")
    pdf.save(path)
    return path


def test_scanned_page_uses_ocr(tmp_path, monkeypatch):
    path = scanned(tmp_path / "s.pdf")
    page = ParsedPage(
        page=1,
        normalized_text="OCR 85 kA",
        used_ocr=True,
        blocks=[{"block_id": "x", "page": 1, "text": "OCR 85 kA"}],
    )
    calls = []
    monkeypatch.setattr(
        docling_parser, "convert_page", lambda p, n, ocr: calls.append((n, ocr)) or page
    )
    document, warnings, _ = router.parse_document(path, DocumentType.BID)
    assert calls == [(1, True)] and not warnings
    assert document.pages[0].used_ocr and document.pages[0].blocks[0].text == "OCR 85 kA"
    assert "65 kA" in document.pages[1].normalized_text and not document.pages[1].used_ocr


def test_unreadable_page_is_a_warning(tmp_path, monkeypatch):
    path = scanned(tmp_path / "s.pdf")

    def broken(*args, **kwargs):
        raise RuntimeError("no model")

    monkeypatch.setattr(docling_parser, "convert_page", broken)
    document, warnings, _ = router.parse_document(path, DocumentType.BID)
    assert [(w.code, w.page) for w in warnings] == [(ErrorCode.PAGE_UNREADABLE, 1)]
    assert [p.readable for p in document.pages] == [False, True]
    # A failed OCR is tried again, but an unreadable scan that OCR did finish is cached.
    assert not router.parse_document(path, DocumentType.BID)[2]
    empty = ParsedPage(page=1, normalized_text="", used_ocr=True, readable=False)
    monkeypatch.setattr(docling_parser, "convert_page", lambda *a, **k: empty)
    router.parse_document(path, DocumentType.BID)
    _, warnings, hit = router.parse_document(path, DocumentType.BID)
    assert hit and [w.page for w in warnings] == [1]


def test_bad_files(tmp_path):
    for name, code in (("a.doc", "UNSUPPORTED_FORMAT"), ("a.pdf", "PARSE_FAILED")):
        (tmp_path / name).write_bytes(b"junk")
        with pytest.raises(router.IngestError) as error:
            router.parse_document(tmp_path / name, DocumentType.BID)
        assert error.value.code == code
    with pytest.raises(router.IngestError):
        router.parse_document(tmp_path / "missing.pdf", DocumentType.BID)


def test_word_spec(tmp_path):
    docx = pytest.importorskip("docx")
    word = docx.Document()
    for text in ("PART 2   PRODUCTS", "2.1   RATINGS", "*" * 40, "NOTE: hidden", "*" * 40):
        word.add_paragraph(text)
    word.add_paragraph("Main bus 100 kA.")
    word.save(tmp_path / "s.docx")
    document, _, _ = router.parse_document(tmp_path / "s.docx", DocumentType.SPEC)
    assert not document.pages
    assert document.blocks[-1].text == "Main bus 100 kA."
    assert document.blocks[-1].section_number == "2.1"
    assert "hidden" not in " ".join(b.text for b in document.blocks)


def test_word_timeout(tmp_path, monkeypatch):
    stop = threading.Event()

    class Stuck:
        def convert(self, path):
            stop.wait(5)

    monkeypatch.setattr(docling_parser, "flow_converter", Stuck)
    monkeypatch.setattr(docling_parser, "FLOW_TIMEOUT_SECONDS", 0.2)
    (tmp_path / "s.docx").write_bytes(b"stuck")
    with pytest.raises(router.IngestError) as raised:
        router.parse_document(tmp_path / "s.docx", DocumentType.SPEC)
    stop.set()
    assert raised.value.code is ErrorCode.PARSE_FAILED
    assert "longer than" in str(raised.value)


def test_spreadsheets(tmp_path):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Bid"
    sheet.append(["Item", "Price", "Share"])
    sheet.append(["Switchgear", 65000.0, 0.1])
    sheet["C2"].number_format = "0%"
    sheet.append(["Total", "=B2", None])
    book.save(tmp_path / "b.xlsx")
    table = router.parse_document(tmp_path / "b.xlsx", DocumentType.BID)[0].tables[0]
    texts = {(c.row, c.col): c.text for c in table.cells}
    assert table.sheet == "Bid" and column_headers(table, 1) == ["Price"]
    assert (texts[1, 1], texts[1, 2], texts[2, 1]) == ("65000", "10%", "=B2")
    (tmp_path / "b.csv").write_bytes("Item;Price\n\nCaf\u00e9;5,50\n".encode("cp1252"))
    table = router.parse_document(tmp_path / "b.csv", DocumentType.BID)[0].tables[0]
    assert [(c.row, c.col, c.text) for c in table.cells][-2:] == [
        (2, 0, "Caf\u00e9"),
        (2, 1, "5,50"),
    ]


def make_page(value="65", label="Withstand", header="800"):
    def cell(row, col, text):
        box = {"x0": col * 50, "y0": row * 20, "x1": col * 50 + 50, "y1": row * 20 + 20}
        return {"row": row, "col": col, "text": text, "bbox": box}

    cells = [cell(0, 0, ""), cell(0, 1, header), cell(1, 0, label), cell(1, 1, value)]
    table = ParsedTable(table_id="t", page=1, cells=cells)
    mark_headers(table.cells)
    return ParsedPage(page=1, normalized_text=f"{header} {label} {value}", tables=[table])


@pytest.mark.parametrize(
    ("second", "agree"),
    [
        ({}, True),
        ({"value": " 6 5"}, True),
        ({"value": "85"}, False),
        ({"value": ""}, False),
        ({"label": "Close and latch"}, False),
        ({"header": "1600"}, False),
    ],
)
def test_crosscheck_cells(second, agree):
    ref = {"table_id": "t", "row": 1, "col": 1}
    evidence = Evidence(document_id="d", page=1, table_ref=ref, quote="65")
    assert (find_conflicts(evidence, make_page(), make_page(**second)) == []) is agree


def test_conflict_warning_details():
    ref = {"table_id": "t", "row": 1, "col": 1}
    evidence = Evidence(document_id="d", page=1, table_ref=ref, quote="65")
    (warning,) = find_conflicts(evidence, make_page(), make_page(value="85"))
    assert warning.code is ErrorCode.TABLE_EXTRACTION_CONFLICT
    assert (warning.details["value_a"], warning.details["value_b"]) == ("65", "85")
    assert '"column_headers":["800"]' in warning.details["table_ref"]


def test_real_docling_cell_fields():
    """Guards against Docling renaming its table fields."""
    from docling_core.types.doc import TableCell as DoclingCell
    from docling_core.types.doc import TableData, TableItem

    cell = DoclingCell(
        text="100\u2461",
        start_row_offset_idx=1,
        end_row_offset_idx=3,
        start_col_offset_idx=2,
        end_col_offset_idx=3,
    )
    data = TableData(table_cells=[cell], num_rows=3, num_cols=3)
    item = TableItem(self_ref="#/tables/0", data=data)
    (out,) = docling_parser._table(item, "t", None, 0, ()).cells
    assert (out.row, out.col, out.row_span, out.text) == (1, 2, 2, "100")
    assert out.footnote_markers == ["\u2461"]


def test_crosscheck_text():
    evidence = Evidence(document_id="d", page=1, quote="65")
    assert not find_conflicts(evidence, make_page(), make_page())
    assert find_conflicts(evidence, make_page(), make_page(value="85"))


def test_second_opinion_is_cached_per_page(tmp_path, monkeypatch):
    path = scanned(tmp_path / "s.pdf")
    calls = []

    def convert(p, number, ocr, known=()):
        calls.append(number)
        return ParsedPage(page=number, normalized_text="x")

    monkeypatch.setattr(docling_parser, "convert_page", convert)
    for number in (1, 2, 1, 2):
        assert docling_parser.second_opinion(path, number).page == number
    assert calls == [1, 2]


def as_document(*pages):
    return ParsedDocument(
        sha256="a" * 64, parser_version="1", parser_config_hash="c", pages=list(pages)
    )


@pytest.mark.parametrize(
    ("case", "quote"), [("11-split-table", "100 kA"), ("16-compound", "65 kA")]
)
def test_split_table_cases(case, quote):
    path = ROOT / "evals/dev" / case / "submittal.pdf"
    document, _, _ = router.parse_document(path, DocumentType.SUBMITTAL)
    first, second = (p.tables[0] for p in document.pages)
    assert second.continues_table_id == first.table_id
    assert table_pages(document, first) == table_pages(document, second) == [1, 2]
    cell = next(c for c in first.cells if quote in c.text)
    ref = make_table_ref(document, first, cell.row, cell.col)
    assert ref.pages == [1, 2]
    evidence = Evidence(document_id="d", page=1, table_ref=ref, quote=quote)
    assert quote_exists(document, evidence)
    withstand = next(c for c in second.cells if c.text.startswith("100 kA") and "for" in c.text)
    assert withstand.text.endswith("60 Hz, for 0.5 seconds")
    assert not any(c.text == "0.5 seconds" for c in second.cells)
    ref = make_table_ref(document, second, withstand.row, withstand.col)
    quote = "100 kA rms symmetrical at 480 V AC, 60 Hz, for 0.5 seconds"
    assert quote_exists(document, Evidence(document_id="d", page=2, table_ref=ref, quote=quote))


@pytest.mark.parametrize(
    ("above", "below", "joined"),
    [
        ("100 kA at 480 V, for", "0.5 seconds", True),
        ("Copper bus,", "tin plated", True),
        ("Copper bus", "tin plated", True),
        ("65 kA", "85 kA", False),
        ("Provided.", "Optional", False),
    ],
)
def test_join_wrapped(above, below, joined):
    cells = [
        TableCell(row=0, col=0, text="Rating"),
        TableCell(row=0, col=1, text=above),
        TableCell(row=1, col=0, text=""),
        TableCell(row=1, col=1, text=below),
    ]
    join_wrapped(cells)
    assert (cells[1].text == f"{above} {below}") is joined
    assert (cells[3].text == "") is joined
    labelled = [
        TableCell(row=0, col=1, text=above),
        TableCell(row=1, col=0, text="Next"),
        TableCell(row=1, col=1, text=below),
    ]
    join_wrapped(labelled)
    assert labelled[0].text == above


def test_ruled_line_keeps_rows_apart():
    box = {"x0": 100, "x1": 300}
    cells = [
        TableCell(row=0, col=1, text="100 kA, for", bbox=box | {"y0": 0, "y1": 14}),
        TableCell(row=1, col=1, text="0.5 seconds", bbox=box | {"y0": 14, "y1": 28}),
    ]
    join_wrapped(cells, [(14.0, 0.0, 400.0)])
    assert cells[1].text == "0.5 seconds"
    join_wrapped(cells, [(-1.0, 0.0, 400.0), (30.0, 0.0, 400.0)])
    assert cells[0].text == "100 kA, for 0.5 seconds"


def edge_tables(title="", shift=0, top=60):
    """Two pages: a table with headers ending page 1, and one without starting page 2."""

    def part(page, rows, y0):
        cells = [
            {
                "row": r,
                "col": c,
                "text": text,
                "bbox": {"x0": x, "y0": y, "x1": x + 90, "y1": y + 20},
            }
            for r, row in enumerate(rows)
            for c, text in enumerate(row)
            for x, y in [(100 * c + (shift if page == 2 else 0), y0 + 20 * r)]
        ]
        box = {"x0": 0, "y0": y0, "x1": 190, "y1": y0 + 20 * len(rows)}
        table = ParsedTable(table_id=f"p{page}", page=page, cells=cells, bbox=box)
        mark_headers(table.cells)
        return ParsedPage(page=page, normalized_text="", height=800, tables=[table])

    first = part(1, [["", "480 V"], ["Bus", "65 kA"]], 700)
    return [first, part(2, [["Main" + title, "85 kA"]], top)]


@pytest.mark.parametrize(
    ("changes", "linked"),
    [
        ({}, True),
        ({"shift": 40}, False),
        ({"top": 500}, False),
        ({"top": 500, "title": " Table 1 continued"}, True),
    ],
)
def test_split_table_link_rules(changes, linked):
    pages = edge_tables(**changes)
    link_split_tables(pages)
    document = as_document(*pages)
    second = pages[1].tables[0]
    assert bool(second.continues_table_id) is linked
    expected = ["480 V"] if linked else []
    ref = make_table_ref(document, second, 0, 1)
    assert ref.column_headers == expected
    assert ref.pages == ([1, 2] if linked else [])


def condition_table(label, value):
    rows = [["", "", "L"], ["Short-circuit", label, value]]
    cells = [
        {"row": r, "col": c, "text": t} for r, row in enumerate(rows) for c, t in enumerate(row)
    ]
    table = ParsedTable(table_id="t", page=1, cells=cells)
    mark_headers(table.cells)
    return as_document(ParsedPage(page=1, normalized_text="", tables=[table])), table


def test_each_value_gets_its_condition():
    document, table = condition_table("254VAC\n508VAC\n635VAC", "100\n100\n85")
    values = [(v, r.column_headers) for v, r in cell_values(document, table, 1, 2)]
    assert values == [
        ("100", ["L", "254VAC"]),
        ("100", ["L", "508VAC"]),
        ("85", ["L", "635VAC"]),
    ]
    joined = make_table_ref(document, table, 1, 2).column_headers
    assert joined == ["L", "254VAC | 508VAC | 635VAC"]


def test_unclear_condition_is_not_guessed():
    document, table = condition_table("254V AC\n508V AC\n635V AC", "150\n85")
    ((value, ref),) = cell_values(document, table, 1, 2)
    assert value == "150\n85"
    assert ref.column_headers == ["L", "254V AC | 508V AC | 635V AC"]
    document, table = condition_table("operating\ncycles", "12,500")
    assert make_table_ref(document, table, 1, 2).column_headers == ["L"]


@pytest.mark.skipif(not SIEMENS.exists(), reason="run scripts/fetch_sources.py")
def test_siemens_voltages():
    with pymupdf.open(SIEMENS) as pdf:
        tables = pdf_parser._tables(pdf[11], 12, pdf_parser.raised_marks(pdf[11]))
    document = as_document(ParsedPage(page=12, normalized_text="", tables=tables))
    big = next(t for t in tables if column_headers(t, 2)[0] == "Frame Size III")
    small = next(t for t in tables if t is not big)

    def read(table, row, col):
        return [(v, r.column_headers[-1]) for v, r in cell_values(document, table, row, col)]

    assert read(small, 3, 5) == [("100", "254VAC"), ("100", "508VAC"), ("85", "635VAC")]
    assert read(big, 3, 2) == [("150", "254V AC"), ("150", "508V AC")]
    assert read(big, 4, 2) == [("85", "635V AC")]
    assert make_table_ref(document, small, 7, 2).column_headers == ["Frame Size II", "800"]
