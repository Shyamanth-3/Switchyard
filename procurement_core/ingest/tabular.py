"""Spreadsheet and CSV bids."""

from pathlib import Path

from procurement_core.schemas.documents import ParsedDocument


def parse_tabular(path: Path) -> ParsedDocument:
    """Read an xlsx or csv file, with one table per sheet and no pages."""
    raise NotImplementedError
