"""Small, deterministic PDF/XLSX writers and independent readback for fixture citations."""

import hashlib
import io
import textwrap
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree

import pymupdf
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from reportlab.pdfgen.canvas import Canvas

from procurement_core.schemas.documents import ParsedDocument, ParsedPage, ParsedTable, TableCell


def write_pdf(path: Path, pages: list[list[str]], *, table: bool = False) -> None:
    pdf = Canvas(str(path), pagesize=(612, 792), invariant=1)
    pdf.setTitle(path.stem)
    pdf.setAuthor("Switchyard synthetic fixture generator")
    for number, lines in enumerate(pages, 1):
        pdf.setFont("Courier", 10)
        y = 40
        for index, line in enumerate(lines):
            if table and " | " in line:
                label, value = line.split(" | ", 1)
                labels = textwrap.wrap(label + " |", width=38)
                values = textwrap.wrap(value, width=48)
                height = 14 * max(len(labels), len(values)) + 6
                if y + height > 750:
                    raise ValueError(f"Table overflow in {path}")
                bottom = 792 - y - height + 10
                pdf.rect(36, bottom, 540, height)
                pdf.line(276, bottom, 276, bottom + height)
                for offset, part in enumerate(labels):
                    pdf.drawString(42, 792 - y - 14 * offset, part)
                for offset, part in enumerate(values):
                    pdf.drawString(282, 792 - y - 14 * offset, part)
                y += height + 5
                continue
            if line.startswith("Footnote "):
                y = 720
                pdf.setFont("Courier", 8)
            wrapped = textwrap.wrap(line, width=86, replace_whitespace=True) or [""]
            if y + 14 * len(wrapped) > 750:
                raise ValueError(f"Page overflow in {path}")
            if table and index > 1:
                pdf.rect(36, 792 - y - 14 * len(wrapped) + 10, 540, 14 * len(wrapped))
            for part in wrapped:
                pdf.drawString(42, 792 - y, part)
                y += 14
            y += 5 if table else 0
        pdf.setFont("Helvetica", 9)
        pdf.drawString(42, 17, f"Page {number}")
        pdf.showPage()
    pdf.save()


def write_spec_pdf(path: Path, text: str) -> None:
    lines = []
    for line in text.splitlines():
        lines.extend(textwrap.wrap(line, width=86) or [""])
    write_pdf(path, [lines[i : i + 49] for i in range(0, len(lines), 49)])


def write_xlsx(path: Path, lines: list[str]) -> None:
    wb = Workbook()
    sheet = wb.active
    sheet.title = "Bid"
    for line in lines:
        sheet.append([line])
    sheet.column_dimensions["A"].width = 110
    sheet.freeze_panes = "A3"
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="243746")
    wb.properties.created = wb.properties.modified = datetime(2026, 12, 3)
    for row in sheet:
        for cell in row:
            if str(cell.value).startswith("Footnote "):
                cell.font = Font(size=8, italic=True)
    wb.save(path)
    # XLSX is a ZIP: normalize member timestamps for reproducible document hashes.
    buffer = io.BytesIO()
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(buffer, "w") as target:
        for name in sorted(source.namelist()):
            member = zipfile.ZipInfo(name, date_time=(2026, 12, 3, 0, 0, 0))
            member.compress_type = zipfile.ZIP_DEFLATED
            payload = source.read(name)
            if name == "docProps/core.xml":
                core = ElementTree.fromstring(payload)
                core.find("{http://purl.org/dc/terms/}modified").text = "2026-12-03T00:00:00Z"
                payload = ElementTree.tostring(core, encoding="utf-8")
            target.writestr(member, payload)
    path.write_bytes(buffer.getvalue())


def readback(path: Path) -> ParsedDocument:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if path.suffix == ".pdf":
        with pymupdf.open(path) as pdf:
            return ParsedDocument(
                sha256=digest,
                parser_version="eval-reference-pymupdf-v1",
                parser_config_hash="text-v1",
                pages=[
                    ParsedPage(page=i, normalized_text=page.get_text())
                    for i, page in enumerate(pdf, 1)
                ],
            )
    wb = load_workbook(path, data_only=True)
    try:
        sheet = wb["Bid"]
        return ParsedDocument(
            sha256=digest,
            parser_version="eval-reference-openpyxl-v1",
            parser_config_hash="cells-v1",
            tables=[
                ParsedTable(
                    table_id="Bid",
                    sheet="Bid",
                    cells=[
                        TableCell(row=r, col=c, text=str(value))
                        for r, row in enumerate(sheet.iter_rows(values_only=True))
                        for c, value in enumerate(row)
                        if value is not None
                    ],
                )
            ],
        )
    finally:
        wb.close()
