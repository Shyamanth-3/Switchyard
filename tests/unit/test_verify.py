import pytest
from pydantic import ValidationError

from procurement_core.evidence.verify import quote_exists, verify_evidence
from procurement_core.ingest.normalize import normalize_text
from procurement_core.schemas.common import Evidence
from procurement_core.schemas.documents import ParsedDocument

TABLE = {
    "table_id": "t1",
    "sheet": "Bid",
    "cells": [
        {"row": 0, "col": 0, "text": "Rating"},
        {"row": 0, "col": 1, "text": "65 kA"},
        {"row": 1, "col": 0, "text": "Freight"},
        {"row": 1, "col": 1, "text": "excluded"},
    ],
}
BLOCK = {"block_id": "b", "section_number": "2.1", "paragraph_index": 4, "text": "Main bus 65 kA."}
BASE = {"sha256": "a" * 64, "parser_version": "1", "parser_config_hash": "c"}
PDF = ParsedDocument.model_validate(
    BASE
    | {
        "pages": [
            {"page": 1, "normalized_text": "Main bus 65 kA. Cost 65,000 USD, 0.5 kV."},
            {"page": 2, "normalized_text": "Rating 65 kA", "tables": [TABLE | {"page": 2}]},
        ]
    }
)
EXCEL = ParsedDocument.model_validate(BASE | {"tables": [TABLE]})
WORD = ParsedDocument.model_validate(BASE | {"blocks": [BLOCK]})


def cell(**changes):
    return {"table_ref": {"table_id": "t1", "sheet": "Bid", "row": 0, "col": 1} | changes}


def para(**changes):
    return {"paragraph_ref": {"section_number": "2.1", "paragraph_index": 4} | changes}


@pytest.mark.parametrize(
    ("document", "locator", "quote", "expected"),
    [
        (PDF, {"page": 1}, "Main  bus\n65 kA", True),
        (PDF, {"page": 2}, "Main bus", False),
        (PDF, {"page": 9}, "Main bus", False),
        (PDF, {"page": 1}, "5 kA", False),
        (PDF, {"page": 1}, "000 USD", False),
        (PDF, {"page": 1}, "5 kV", False),
        (PDF, {"page": 1}, "65", True),
        (PDF, {"page": 2} | cell(), "65 kA", True),
        (PDF, {"page": 1} | cell(), "65 kA", False),
        (EXCEL, cell(), "65 kA", True),
        (EXCEL, cell(), "excluded", False),
        (EXCEL, cell(col=None), "Rating 65 kA", True),
        (EXCEL, cell(sheet="Other"), "65 kA", False),
        (EXCEL, cell(table_id="t2"), "65 kA", False),
        (EXCEL, cell(row=9), "65 kA", False),
        (EXCEL, {"page": 1}, "65 kA", False),
        (WORD, para(), "65 kA", True),
        (WORD, para(section_number=None), "65 kA", True),
        (WORD, para(), "100 kA", False),
        (WORD, para(paragraph_index=5), "65 kA", False),
        (WORD, para(section_number="3.1"), "65 kA", False),
    ],
)
def test_quote_check_for_each_locator(document, locator, quote, expected):
    evidence = Evidence.model_validate({"document_id": "d", "quote": quote} | locator)
    assert quote_exists(document, evidence) is expected
    assert verify_evidence(evidence, document).verified is expected


def test_verification_overrides_a_false_claim():
    evidence = Evidence(document_id="d", page=1, quote="invented", verified=True)
    assert not verify_evidence(evidence, PDF).verified


def test_evidence_needs_a_locator():
    with pytest.raises(ValidationError, match="needs a page"):
        Evidence(document_id="d", quote="x", section_path="2.1")


def test_locators_are_unique():
    with pytest.raises(ValidationError):
        ParsedDocument.model_validate(BASE | {"tables": [TABLE, TABLE]})
    with pytest.raises(ValidationError):
        ParsedDocument.model_validate(BASE | {"blocks": [BLOCK, BLOCK]})


def test_normalization():
    text = "e\ufb03cient  switch-\n gear 5\u201310"
    assert normalize_text(text) == "efficient switchgear 5-10"
