"""Check that quotes exist in the parsed text."""

from procurement_core.schemas.common import Evidence
from procurement_core.schemas.documents import ParsedDocument


def quote_exists(document: ParsedDocument, page: int, quote: str) -> bool:
    """Check the normalized quote against one normalized page."""
    raise NotImplementedError


def verify_evidence(evidence: Evidence, document: ParsedDocument) -> Evidence:
    """Return a copy with verified set from the document text."""
    raise NotImplementedError
