"""Check that quotes exist in the parsed text."""

import re

from procurement_core.ingest.normalize import normalize_text
from procurement_core.schemas.common import Evidence
from procurement_core.schemas.documents import ParsedDocument


def _flatten(text: str) -> str:
    """One line, ignoring hyphens between letters: a line break may have removed one."""
    text = " ".join(normalize_text(text).split())
    return re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z])", "", text)


def contains(text: str, quote: str) -> bool:
    """Match whole words and numbers, so '5 kA' is not found inside '65 kA' or '0.5 kA'."""
    quote = _flatten(quote)
    if not quote:
        return False
    start = r"(?<!\w)(?<!\d[.,])" if quote[0].isalnum() else ""
    if quote[0].isdigit():
        start += r"(?<!\s-)(?<!\(-)"  # '25 C' is not found inside '-25 C'
    end = r"(?!\w)(?![.,]\d)" if quote[-1].isalnum() else ""
    return re.search(start + re.escape(quote) + end, " " + _flatten(text)) is not None


def quote_exists(document: ParsedDocument, evidence: Evidence) -> bool:
    """Check the quote at every locator given. The caller passes the cited document."""
    texts: list[str] = []

    if evidence.page is not None:
        pages = [p for p in document.pages if p.page == evidence.page]
        if not pages:
            return False
        texts.append(pages[0].normalized_text)

    if (ref := evidence.table_ref) is not None:
        tables = [t for t in document.tables if evidence.page in (None, t.page)]
        for page in document.pages:
            if evidence.page in (None, page.page):
                tables += page.tables
        tables = [t for t in tables if t.table_id == ref.table_id and ref.sheet in (None, t.sheet)]
        if not tables:
            return False
        cells = [
            c
            for c in sorted(tables[0].cells, key=lambda c: (c.row, c.col))
            if (ref.row is None or c.row <= ref.row < c.row + c.row_span)
            and (ref.col is None or c.col <= ref.col < c.col + c.col_span)
        ]
        texts.append(" ".join(c.text for c in cells))

    if (para := evidence.paragraph_ref) is not None:
        blocks = [b for b in document.blocks if evidence.page in (None, b.page)]
        for page in document.pages:
            if evidence.page in (None, page.page):
                blocks += page.blocks
        blocks = [
            b
            for b in blocks
            if b.paragraph_index == para.paragraph_index
            and para.section_number in (None, b.section_number)
        ]
        if not blocks:
            return False
        texts.append(blocks[0].text)

    return all(contains(text, evidence.quote) for text in texts)


def evidence_used_ocr(document: ParsedDocument, evidence: Evidence) -> bool:
    """True if OCR read any page this evidence relies on, including a joined table's other pages."""
    ref, para = evidence.table_ref, evidence.paragraph_ref
    cited = {evidence.page, *(ref.pages if ref else [])}
    return any(
        page.used_ocr
        and (
            page.page in cited
            or (ref is not None and any(t.table_id == ref.table_id for t in page.tables))
            or (
                para is not None
                and any(b.paragraph_index == para.paragraph_index for b in page.blocks)
            )
        )
        for page in document.pages
    )


def verify_evidence(evidence: Evidence, document: ParsedDocument) -> Evidence:
    """Return a copy with verified and used_ocr set from the document, whatever was claimed."""
    return evidence.model_copy(
        update={
            "verified": quote_exists(document, evidence),
            "used_ocr": evidence_used_ocr(document, evidence),
        }
    )
