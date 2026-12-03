"""Docling to pages, text blocks, tables, boxes and section paths."""

from pathlib import Path

from procurement_core.schemas.common import Warning
from procurement_core.schemas.documents import ParsedDocument


def parse_document(path: Path) -> tuple[ParsedDocument, list[Warning]]:
    """Parse a PDF, DOCX or HTML file. Unreadable pages become warnings."""
    raise NotImplementedError
