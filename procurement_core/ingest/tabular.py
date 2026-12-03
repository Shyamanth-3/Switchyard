"""Spreadsheet and CSV files."""

import csv
import io
from datetime import date, datetime, time
from pathlib import Path

import openpyxl

from procurement_core.schemas.documents import ParsedDocument, ParsedTable, TableCell

from .cache import config_hash, file_sha256
from .tables import mark_headers

PARSER_VERSION = f"tabular-1+openpyxl{openpyxl.__version__}"
CONFIG_HASH = config_hash({"route": "tabular", "ocr": False})


def _text(value, number_format: str = "") -> str:
    if value is None:
        return ""
    if isinstance(value, datetime) and value.time() == time(0):
        value = value.date()
    if isinstance(value, date | datetime):
        return value.isoformat()
    if isinstance(value, float):
        if "%" in number_format:
            return f"{value * 100:.10g}%"
        return str(int(value)) if value.is_integer() else repr(value)
    return str(value)


def _rows_to_table(table_id: str, sheet: str | None, rows: list[list[str]]) -> ParsedTable:
    cells = [
        TableCell(row=r, col=c, text=text)
        for r, row in enumerate(rows)
        for c, text in enumerate(row)
        if text.strip()
    ]
    mark_headers(cells)
    return ParsedTable(table_id=table_id, sheet=sheet, cells=cells)


def _csv_rows(data: bytes) -> list[list[str]]:
    try:
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return list(csv.reader(io.StringIO(text, newline=""), dialect))


def parse_tabular(path: Path) -> ParsedDocument:
    """Read an xlsx or csv file, with one table per sheet and no pages."""
    data = path.read_bytes()
    tables: list[ParsedTable] = []
    if path.suffix.lower() == ".csv":
        tables.append(_rows_to_table("t0", None, _csv_rows(data)))
    else:
        values = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        formulas = openpyxl.load_workbook(io.BytesIO(data))
        for sheet in values.worksheets:
            raw = formulas[sheet.title]
            rows = []
            for row in sheet.iter_rows():
                # A formula that was never calculated shows as its formula, not as blank.
                rows.append(
                    [
                        _text(c.value, c.number_format)
                        or _text(raw.cell(row=c.row, column=j).value)
                        for j, c in enumerate(row, start=1)
                    ]
                )
            table = _rows_to_table(f"t{len(tables)}", sheet.title, rows)
            at = {(c.row, c.col): c for c in table.cells}
            for area in sheet.merged_cells.ranges:
                if cell := at.get((area.min_row - 1, area.min_col - 1)):
                    cell.row_span = area.max_row - area.min_row + 1
                    cell.col_span = area.max_col - area.min_col + 1
            mark_headers(table.cells)
            tables.append(table)
    return ParsedDocument(
        sha256=file_sha256(data),
        parser_version=PARSER_VERSION,
        parser_config_hash=CONFIG_HASH,
        tables=tables,
    )
