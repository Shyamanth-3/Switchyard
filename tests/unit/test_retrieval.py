from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from procurement_core.evidence.verify import quote_exists
from procurement_core.retrieval import concepts
from procurement_core.retrieval.bm25_index import BM25Index, tokenize
from procurement_core.retrieval.filters import SearchFilter
from procurement_core.schemas.common import Evidence
from procurement_core.schemas.documents import DocumentRecord, DocumentType, ParsedDocument

TERMS = [
    concepts.Concept(
        term="widget rating", related_term="gizmo level", relation="equivalent", source="test"
    ),
    concepts.Concept(
        term="widget rating", related_term="doodad", relation="related_not_equivalent", source="t"
    ),
]


def record(document_id, kind=DocumentType.SUBMITTAL, vendor=None):
    return DocumentRecord(
        document_id=document_id,
        project_id="p",
        vendor_id=vendor,
        document_type=kind,
        sha256="a" * 64,
        filename="f",
        page_count=1,
        parser_version="1",
        ingested_at=datetime.now(UTC),
    )


def document(texts, **extra):
    blocks = [
        {"block_id": str(i), "paragraph_index": i, "text": t, "section_path": s}
        for i, (s, t) in enumerate(texts)
    ]
    return ParsedDocument.model_validate(
        {"sha256": "a" * 64, "parser_version": "1", "parser_config_hash": "c", "blocks": blocks}
        | extra
    )


@pytest.fixture
def curated(monkeypatch):
    monkeypatch.setattr(concepts, "load", lambda: TERMS)


def test_tokens():
    assert tokenize("65,000 A breakers at 65kA") == ["65000", "a", "breaker", "at", "65", "ka"]
    assert tokenize("IEEE C37.20.1") == ["ieee", "c37.20.1"]


def test_best_match_first_and_no_match_is_empty():
    index = BM25Index([(record("d"), document([("2.1", "bus rating 65 kA"), ("2.2", "paint")]))])
    assert index.search("main bus rating")[0].text == "bus rating 65 kA"
    assert index.search("zebra") == []
    assert BM25Index([]).search("x") == []


def test_filters():
    doc = document([("2.2.1 Ratings", "bus one"), ("2.20 Paint", "bus two")])
    index = BM25Index(
        [(record("a", vendor="v1"), doc), (record("b", DocumentType.SPEC, vendor="v2"), doc)]
    )

    def ids(**kw):
        return {(h.document_id, h.text) for h in index.search("bus", SearchFilter(**kw))}

    assert ids(vendor_id="v1") == {("a", "bus one"), ("a", "bus two")}
    assert {d for d, _ in ids(document_type=DocumentType.SPEC)} == {"b"}
    assert {d for d, _ in ids(document_ids=frozenset({"b"}))} == {"b"}
    assert {t for _, t in ids(section_path_prefix="2.2")} == {"bus one"}


def test_expansion_is_labelled_both_ways_and_ranks_related_lower(curated):
    assert [(t.term, t.relation) for t in concepts.expand("the Widget-Rating")] == [
        ("gizmo level", "equivalent"),
        ("doodad", "related_not_equivalent"),
    ]
    assert [t.term for t in concepts.expand("gizmo level")] == ["widget rating"]
    assert concepts.expand("widget") == []
    index = BM25Index([(record("d"), document([("1", "doodad here"), ("2", "gizmo here")]))])
    assert [h.text for h in index.search("widget rating")] == ["gizmo here", "doodad here"]


def test_table_row_hit_is_quotable():
    table = {
        "table_id": "t",
        "cells": [
            {"row": 0, "col": 0, "text": "Item", "is_header": True},
            {"row": 0, "col": 1, "text": "Interrupting rating", "is_header": True},
            {"row": 1, "col": 0, "text": "Breaker"},
            {"row": 1, "col": 1, "text": "65 kA"},
        ],
    }
    doc = document([], tables=[table])
    hit = next(h for h in BM25Index([(record("d"), doc)]).search("interrupting 65 kA breaker"))
    assert hit.table_ref.row == 1
    assert quote_exists(doc, Evidence(document_id="d", table_ref=hit.table_ref, quote=hit.text))


def test_concepts_file_loads_and_rejects_bad_entries(tmp_path):
    concepts.load.__wrapped__(concepts.CONCEPTS_FILE)
    bad = tmp_path / "c.yaml"
    bad.write_text("concepts: [{term: a, related_term: b, relation: same, source: s}]")
    with pytest.raises(ValidationError):
        concepts.load.__wrapped__(bad)
