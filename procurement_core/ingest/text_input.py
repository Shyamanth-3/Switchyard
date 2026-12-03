"""Pasted emails and plain text."""

import re

from procurement_core.schemas.documents import ParsedDocument, TextBlock

from .cache import config_hash, file_sha256

PARSER_VERSION = "text-1"
CONFIG_HASH = config_hash({"route": "text", "ocr": False})


def parse_text(text: str) -> ParsedDocument:
    """Wrap plain text as paragraph blocks with no pages."""
    paragraphs = [p.strip() for p in re.split(r"\r?\n[ \t]*\r?\n", text) if p.strip()]
    return ParsedDocument(
        sha256=file_sha256(text.encode()),
        parser_version=PARSER_VERSION,
        parser_config_hash=CONFIG_HASH,
        blocks=[
            TextBlock(block_id=f"b{i}", paragraph_index=i, text=p, label="paragraph")
            for i, p in enumerate(paragraphs)
        ],
    )
