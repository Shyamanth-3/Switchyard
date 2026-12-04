"""Independent fixture citation check; never trusts the supplied verified flag."""

import re

from procurement_core.schemas.common import Evidence
from procurement_core.schemas.documents import ParsedDocument


def normalize(text: str) -> str:
    return " ".join(re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text).split())


def verifies(evidence: Evidence, documents: dict[str, ParsedDocument]) -> bool:
    doc = documents.get(evidence.document_id)
    if doc is None:
        return False
    quote = normalize(evidence.quote)
    pages = [p for p in doc.pages if p.page == evidence.page]
    if evidence.page is not None and (
        not pages or quote not in normalize(pages[0].normalized_text)
    ):
        return False
    blocks = doc.blocks + [b for p in doc.pages for b in p.blocks]
    tables = doc.tables + [t for p in doc.pages for t in p.tables]
    if evidence.page is not None:
        blocks = [b for b in blocks if b.page == evidence.page]
        tables = [t for t in tables if t.page == evidence.page]
    if evidence.paragraph_ref:
        ref = evidence.paragraph_ref
        matches = [
            b
            for b in blocks
            if b.paragraph_index == ref.paragraph_index
            and (ref.section_number is None or b.section_number == ref.section_number)
        ]
        if not matches or not any(quote in normalize(b.text) for b in matches):
            return False
    if evidence.table_ref:
        ref = evidence.table_ref
        # A sheet name is the stable identity; parsers number tables differently.
        matches = [
            t for t in tables if (t.sheet == ref.sheet if ref.sheet else t.table_id == ref.table_id)
        ]
        cells = [
            c
            for t in matches
            for c in t.cells
            if (ref.row is None or c.row == ref.row) and (ref.col is None or c.col == ref.col)
        ]
        if not cells or quote not in normalize(" ".join(c.text for c in cells)):
            return False
    return True


def collect_evidence(value):
    """Visit nested schema objects, including spec and commercial citations."""
    if isinstance(value, Evidence):
        yield value
    elif hasattr(type(value), "model_fields"):
        for name in type(value).model_fields:
            yield from collect_evidence(getattr(value, name))
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from collect_evidence(item)
