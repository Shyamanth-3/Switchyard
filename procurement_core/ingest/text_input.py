"""Pasted emails and plain text."""

from procurement_core.schemas.documents import ParsedDocument


def parse_text(text: str) -> ParsedDocument:
    """Wrap plain text as paragraph blocks with no pages."""
    raise NotImplementedError
