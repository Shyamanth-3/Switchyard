from datetime import date

import pytest
from pydantic import ValidationError

from procurement_core.schemas.bids import (
    AwardRecommendation,
    LeadTime,
    LeveledCell,
    LeveledTotal,
    Money,
)
from procurement_core.schemas.common import ActionItem, BBox, Evidence, TableRef, Warning
from procurement_core.schemas.documents import DocumentRecord, IngestItem, TableCell, TextBlock
from procurement_core.schemas.findings import ComplianceFinding, ComplianceReport, ReviewDecision
from procurement_core.schemas.requirements import Requirement, RequirementSet, StatedValue
from procurement_core.schemas.risk import ArrivalForecast, Assumption, RiskItem
from procurement_core.schemas.service import DraftEmail, LevelBidsRequest
from procurement_core.validators import base

SPEC = {"document_id": "spec", "page": 3, "quote": "100 kA", "verified": True}
SUB = {"document_id": "sub", "page": 1, "quote": "65 kA", "verified": True}
BID = {"document_id": "bid", "page": 1, "quote": "excluded", "verified": True}
REVIEW = {"confidence": 0.9, "needs_human_review": False}


def finding(**changes):
    data = {
        "finding_id": "f1",
        "requirement_id": "2.2.3-a",
        "submittal_document_ids": ["sub"],
        "requirement_kind": "numeric",
        "status": "deviates",
        "decided_by": "validator",
        "spec_evidence": SPEC,
        "submittal_evidence": [SUB],
        "validation": {"outcome": "fail", "reason": "65 kA is below 100 kA"},
        **REVIEW,
    }
    return ComplianceFinding.model_validate(data | changes)


def requirement(**changes):
    data = {
        "requirement_id": "2.2.3-a",
        "paragraph": "2.2.3",
        "spec_document_id": "spec",
        "kind": "numeric",
        "subject": "short-time rating",
        "text": "100 kA minimum",
        "comparator": "minimum",
        "value": {"value_min": 100, "unit": "kA", "basis": {"voltage_v": 480}},
        "evidence": SPEC,
        **REVIEW,
    }
    return Requirement.model_validate(data | changes)


@pytest.mark.parametrize(
    ("model", "old_json", "field", "empty"),
    [
        (TableCell, '{"row": 0, "col": 0, "text": "65 kA"}', "footnote_markers", []),
        (TextBlock, '{"block_id": "b", "text": "65 kA"}', "footnote_markers", []),
        (TableRef, '{"table_id": "t"}', "column_headers", []),
        (TableRef, '{"table_id": "t"}', "pages", []),
        (Evidence, '{"document_id": "d", "page": 1, "quote": "q"}', "used_ocr", False),
        (Warning, '{"code": "PAGE_UNREADABLE", "message": "m"}', "details", {}),
    ],
)
def test_old_json_gets_empty_new_fields(model, old_json, field, empty):
    assert getattr(model.model_validate_json(old_json), field) == empty


def test_inherited_basis_is_optional_and_round_trips():
    assert requirement().inherited_basis == []
    fields = ["voltage_v", "frequency_hz", "duration_s"]
    inherited = requirement(inherited_basis=[{"field": f, "evidence": SPEC} for f in fields])
    assert [i.field for i in inherited.inherited_basis] == fields
    assert Requirement.model_validate_json(inherited.model_dump_json()) == inherited
    with pytest.raises(ValidationError):
        requirement(inherited_basis=[{"field": "test_standard", "evidence": SPEC}])


def test_ocr_and_table_pages_validate():
    evidence = Evidence(
        document_id="sub",
        quote="65 kA",
        used_ocr=True,
        table_ref={"table_id": "t", "pages": [4, 5]},
    )
    assert Evidence.model_validate_json(evidence.model_dump_json()) == evidence
    assert evidence.table_ref.pages == [4, 5]
    with pytest.raises(ValidationError):
        TableRef(table_id="t", pages=[0])


def test_finding_round_trips():
    assert ComplianceFinding.model_validate_json(finding().model_dump_json()) == finding()


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "complies"},
        {"validation": None},
        {"submittal_evidence": []},
        {"submittal_evidence": [SUB | {"verified": False}]},
        {"spec_evidence": SPEC | {"verified": False}},
        {"submittal_evidence": [SUB | {"document_id": "someone-else"}]},
        {"needs_human_review": True},
        {"confidence": 1.1},
        {"confidence": float("nan")},
        {"surprise": 1},
        {"decided_by": None},
    ],
)
def test_unsupported_finding_is_rejected(changes):
    with pytest.raises(ValidationError):
        finding(**changes)


LLM = {
    "requirement_kind": "feature",
    "decided_by": "llm_verified_quote",
    "validation": None,
    "status": "complies",
}
REVIEWED = {"needs_human_review": True, "review_hint": "check page 1"}
MATCH = {"required_term": "a", "found_term": "b", "source": "a cited standard"}


def test_llm_decision_needs_review_or_equivalent_match():
    assert finding(**LLM, **REVIEWED).needs_human_review
    assert finding(**LLM, concept_match=MATCH).concept_match
    with pytest.raises(ValidationError):
        finding(**LLM)


@pytest.mark.parametrize(
    "changes",
    [
        LLM | REVIEWED | {"submittal_evidence": []},
        LLM | REVIEWED | {"submittal_evidence": [SUB | {"verified": False}]},
        LLM | REVIEWED | {"spec_evidence": SPEC | {"verified": False}},
        LLM | REVIEWED | {"validation": {"outcome": "pass", "reason": "x"}},
        LLM | {"status": "deviates", "concept_match": MATCH},
        LLM | {"concept_match": MATCH | {"relation": "related_not_equivalent"}},
        {"concept_match": MATCH},
    ],
)
def test_unsafe_llm_decision_is_rejected(changes):
    with pytest.raises(ValidationError):
        finding(**changes)


@pytest.mark.parametrize("kind", ["feature", "document", "qualitative"])
def test_llm_may_decide_kinds_without_validators(kind):
    assert finding(**(LLM | REVIEWED | {"requirement_kind": kind}))


@pytest.mark.parametrize("extra", [REVIEWED, {"concept_match": MATCH}])
@pytest.mark.parametrize("kind", ["numeric", "standard", "commercial"])
def test_llm_may_not_decide_validator_kinds(kind, extra):
    with pytest.raises(ValidationError, match="only a validator"):
        finding(**(LLM | extra | {"requirement_kind": kind}))


def test_requirement_kind_is_required():
    data = finding().model_dump()
    del data["requirement_kind"]
    with pytest.raises(ValidationError):
        ComplianceFinding.model_validate(data)


def test_missing_lists_pages_searched():
    changes = {"status": "missing", "validation": None, "submittal_evidence": []}
    pages = [{"document_id": "sub", "page": 1}]
    assert finding(**changes, pages_searched=pages).pages_searched[0].page == 1
    with pytest.raises(ValidationError):
        finding(**changes)


def test_insufficient_data_can_have_no_evidence():
    changes = {"status": "insufficient_data", "validation": None, "submittal_evidence": []}
    assert finding(**changes).status == "insufficient_data"


def test_requirement_id_matches_paragraph():
    assert requirement().requirement_id == "2.2.3-a"
    with pytest.raises(ValidationError):
        requirement(requirement_id="9.9-a")


def test_numeric_requirement_needs_bounds_unless_spec_is_unresolved():
    with pytest.raises(ValidationError):
        requirement(value=None)
    with pytest.raises(ValidationError):
        requirement(comparator="range")
    assert requirement(value=None, comparator=None, unresolved_options=["[480]", "[600]"])


def test_requirement_ids_are_unique():
    common = {"run_id": "r", "trace_id": "t", "stats": {"latency_seconds": 1}}
    assert RequirementSet(spec_document_id="spec", requirements=[requirement()], **common)
    with pytest.raises(ValidationError):
        RequirementSet(spec_document_id="spec", requirements=[requirement()] * 2, **common)


@pytest.mark.parametrize(
    "build",
    [
        lambda: StatedValue(value_min=2, value_max=1),
        lambda: BBox(x0=2, y0=0, x1=1, y1=1),
        lambda: LeadTime(min_weeks=3, max_weeks=2, clock_start="not_stated", evidence=[BID]),
        lambda: ArrivalForecast(p50=date(2027, 2, 1), p90=date(2027, 1, 1)),
    ],
)
def test_reversed_values_are_rejected(build):
    with pytest.raises(ValidationError):
        build()


@pytest.mark.parametrize("changes", [{"page": 0}, {"quote": "  "}])
def test_bad_evidence_is_rejected(changes):
    with pytest.raises(ValidationError):
        Evidence.model_validate(SPEC | changes)


def test_ingest_needs_exactly_one_source():
    assert IngestItem(text="hello", document_type="bid")
    for sources in ({}, {"path": "a.pdf", "text": "hello"}):
        with pytest.raises(ValidationError):
            IngestItem(document_type="bid", **sources)


def test_document_cannot_supersede_itself():
    data = {
        "document_id": "d1",
        "project_id": "p1",
        "document_type": "spec",
        "sha256": "a" * 64,
        "filename": "spec.pdf",
        "page_count": 1,
        "parser_version": "1",
        "ingested_at": "2026-12-03T00:00:00Z",
    }
    assert DocumentRecord.model_validate(data)
    with pytest.raises(ValidationError):
        DocumentRecord.model_validate(data | {"supersedes_document_id": "d1"})


def test_gap_must_be_flagged():
    cell = {"scope_item_id": "s", "bid_id": "b", "status": "excluded", "evidence": [BID]}
    assert LeveledCell.model_validate(cell | {"unpriced_gap": True})
    with pytest.raises(ValidationError):
        LeveledCell.model_validate(cell | {"unpriced_gap": False})
    priced = cell | {"stated_price": {"amount": "10.00", "currency": "USD"}}
    assert LeveledCell.model_validate(priced | {"unpriced_gap": False})


def test_incomplete_total_cannot_claim_complete():
    total = Money(amount="1", currency="USD")
    assert LeveledTotal(bid_id="b", total=total, complete=True)
    with pytest.raises(ValidationError):
        LeveledTotal(bid_id="b", total=total, complete=True, unpriced_scope_item_ids=["s"])


def test_no_award_needs_human():
    with pytest.raises(ValidationError):
        AwardRecommendation(reasons=["gaps"], **REVIEW)


def test_award_needs_evidence_unless_no_pick():
    with pytest.raises(ValidationError, match="needs evidence"):
        AwardRecommendation(recommended_bid_id="b", reasons=["lowest"], **REVIEW)
    assert AwardRecommendation(recommended_bid_id="b", reasons=["lowest"], evidence=[BID], **REVIEW)
    assert AwardRecommendation(reasons=["gaps"], **(REVIEW | REVIEWED))


def test_requirement_has_confidence_and_review():
    assert requirement(**REVIEWED).needs_human_review
    with pytest.raises(ValidationError):
        requirement(needs_human_review=True)
    data = requirement().model_dump()
    del data["confidence"]
    with pytest.raises(ValidationError):
        Requirement.model_validate(data)


def test_action_points_to_a_result():
    action = {"priority": 1, "action": "ask vendor", "reason": "deviation"}
    assert ActionItem.model_validate(action | {"finding_ids": ["f1"]})
    ref = {"target_type": "bid", "target_id": "b1"}
    assert ActionItem.model_validate(action | {"result_refs": [ref]})
    for extra in ({}, {"finding_ids": ["f1"], "evidence": [BID]}):
        with pytest.raises(ValidationError):
            ActionItem.model_validate(action | extra)


def test_action_finding_must_exist():
    data = {
        "run_id": "r",
        "trace_id": "t",
        "stats": {"latency_seconds": 1},
        "spec_document_id": "spec",
        "submittal_document_ids": ["sub"],
        "findings": [finding().model_dump()],
    }
    action = {"priority": 1, "action": "a", "reason": "b", "finding_ids": ["f1"]}
    assert ComplianceReport.model_validate(data | {"actions": [action]})
    with pytest.raises(ValidationError, match="unknown finding"):
        ComplianceReport.model_validate(data | {"actions": [action | {"finding_ids": ["f9"]}]})


def test_missing_works_without_pages():
    changes = {"status": "missing", "validation": None, "submittal_evidence": []}
    assert finding(**changes, pages_searched=[{"document_id": "sub"}]).status == "missing"


def test_user_assumption_is_labeled():
    data = {"name": "review", "value": 2, "unit": "weeks"}
    assert Assumption.model_validate(data | {"source": "user_assumption"})
    for extra in ({}, {"source": "user"}, {"source": "user_assumption", "evidence": BID}):
        with pytest.raises(ValidationError):
            Assumption.model_validate(data | extra)


def test_document_assumption_needs_evidence():
    with pytest.raises(ValidationError):
        Assumption(name="review", value=2, unit="weeks", source="document")


def test_risk_float_is_checked():
    data = {
        "item_id": "i",
        "rank": 1,
        "forecast": {"p50": "2027-01-01", "p90": "2027-01-11"},
        "need_by": "2027-01-06",
        "float_days_p50": 5,
        "float_days_p90": -5,
        "suggested_action": "expedite",
        "assumptions": [
            {"name": "review", "value": 2, "unit": "weeks", "source": "user_assumption"}
        ],
        **REVIEW,
    }
    assert RiskItem.model_validate(data)
    with pytest.raises(ValidationError):
        RiskItem.model_validate(data | {"float_days_p90": 5})
    with pytest.raises(ValidationError, match="labeled assumption"):
        RiskItem.model_validate(data | {"assumptions": []})
    assert RiskItem.model_validate(data | {"assumptions": [], "evidence": [BID]})


def test_override_needs_note():
    data = {
        "run_id": "r",
        "target_type": "finding",
        "target_id": "f",
        "decision": "override",
        "reviewer": "me",
        "decided_at": "2026-12-03T00:00:00Z",
    }
    with pytest.raises(ValidationError):
        ReviewDecision.model_validate(data)
    assert ReviewDecision.model_validate(data | {"note": "checked page 4"})


def test_email_is_always_a_draft():
    data = {"vendor_id": "v", "subject": "s", "body": "b", "evidence": [BID]}
    assert DraftEmail.model_validate(data).status == "draft"
    with pytest.raises(ValidationError):
        DraftEmail.model_validate(data | {"status": "sent"})


def test_validators_reexport_the_schema_type():
    result = base.ValidationResult(outcome="pass", reason="ok")
    assert result.outcome is base.ValidationOutcome.PASS


def test_level_bids_terms_are_optional():
    base_request = {"project_id": "p", "bid_document_ids": ["b"]}
    assert LevelBidsRequest.model_validate(base_request).need_by_date is None
    terms = {
        "need_by_date": "2027-03-01",
        "required_freight_terms": "FOB destination",
        "required_payment_terms": "Net 30",
        "order_date": "2027-01-04",
        "approval_date": "2027-02-01",
    }
    request = LevelBidsRequest.model_validate(base_request | terms)
    assert request.order_date == date(2027, 1, 4)
    with pytest.raises(ValidationError):
        LevelBidsRequest.model_validate(base_request | {"required_payment_terms": ""})
