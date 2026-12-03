"""Parse cache keyed by (sha256, parser_version, parser_config_hash)."""

from procurement_core.schemas.documents import ParsedDocument


def load(sha256: str, parser_version: str, parser_config_hash: str) -> ParsedDocument | None:
    """Return the cached parse, or None."""
    raise NotImplementedError


def save(document: ParsedDocument) -> None:
    """Store a parse under its own key fields."""
    raise NotImplementedError
