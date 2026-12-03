import pytest

from procurement_core.evidence.verify import (
    contains,
    evidence_used_ocr,
    quote_exists,
    verify_evidence,
)
from procurement_core.schemas.common import Evidence
from procurement_core.schemas.documents import ParsedDocument, ParsedPage

DOC = ParsedDocument.model_validate(
    {
        "sha256": "a" * 64,
        "parser_version": "1",
        "parser_config_hash": "c",
        "pages": [
            {
                "page": 3,
                "normalized_text": "Main bus 65 kA.",
                "blocks": [
                    {"block_id": "b", "page": 3, "paragraph_index": 7, "text": "Main bus 65 kA."}
                ],
                "tables": [
                    {"table_id": "t", "page": 3, "cells": [{"row": 1, "col": 2, "text": "65\nkA"}]}
                ],
            }
        ],
    }
)


@pytest.mark.parametrize(
    "locator",
    [
        {"page": 3},
        {"table_ref": {"table_id": "t", "row": 1, "col": 2}},
        {"paragraph_ref": {"paragraph_index": 7}},
    ],
)
def test_each_locator(locator):
    for quote, expected in (("65  kA", True), ("5 kA", False), ("100 kA", False)):
        evidence = Evidence.model_validate({"document_id": "d", "quote": quote} | locator)
        assert quote_exists(DOC, evidence) is expected


@pytest.mark.parametrize(
    ("text", "quote", "expected"),
    [
        ("range -25 to 70", "25", False),
        ("-25 C", "25 C", False),
        ("-25 C", "-25 C", True),
        ("5-10 A", "10 A", True),
        ("circuit-\nbreaker", "circuit-breaker", True),
        ("rated 100\u2461 kA", "100 kA", True),
        ("main bus\n\nrating 65\nkA", "bus rating 65 kA", True),
        ("rated 100 kA", "", False),
    ],
)
def test_contains(text, quote, expected):
    assert contains(text, quote) is expected


@pytest.mark.parametrize(
    "locator",
    [{"page": 3}, {"table_ref": {"table_id": "t"}}, {"paragraph_ref": {"paragraph_index": 7}}],
)
def test_ocr_pages_are_reported(locator):
    evidence = Evidence.model_validate({"document_id": "d", "quote": "x"} | locator)
    assert not evidence_used_ocr(DOC, evidence)
    scanned = DOC.model_copy(deep=True)
    scanned.pages[0].used_ocr = True
    assert evidence_used_ocr(scanned, evidence)
    assert verify_evidence(evidence, scanned).used_ocr
    claimed = evidence.model_copy(update={"used_ocr": True})
    assert not verify_evidence(claimed, DOC).used_ocr


def test_joined_table_with_an_ocr_page():
    scanned = DOC.model_copy(deep=True)
    scanned.pages.append(ParsedPage(page=4, normalized_text="", used_ocr=True))
    ref = {"table_id": "t", "row": 1, "col": 2}
    alone = Evidence(document_id="d", page=3, table_ref=ref, quote="65 kA")
    joined = Evidence(document_id="d", page=3, table_ref=ref | {"pages": [3, 4]}, quote="65 kA")
    assert not verify_evidence(alone, scanned).used_ocr
    assert verify_evidence(joined, scanned).used_ocr
