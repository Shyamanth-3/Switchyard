from datetime import UTC, datetime
from pathlib import Path

import pytest

from procurement_core.evidence import confidence
from procurement_core.ingest.router import parse_document
from procurement_core.llm.client import BatchItem, BatchOutput, BatchResult, LLMResponse
from procurement_core.schemas.common import ErrorCode, ErrorDetail, Evidence, Failure, RunStats
from procurement_core.schemas.common import Warning as Warn
from procurement_core.schemas.documents import DocumentRecord, DocumentType, ParsedDocument
from procurement_core.schemas.findings import FindingStatus
from procurement_core.schemas.requirements import (
    MeasurementBasis,
    Requirement,
    RequirementSet,
    StatedValue,
)
from procurement_core.specialists.compliance import defaults, pipeline
from procurement_core.specialists.compliance.completeness import check_completeness
from procurement_core.specialists.compliance.pipeline import Proposal as P
from procurement_core.specialists.compliance.pipeline import check_compliance, quantity_type

DEV = Path(__file__).parents[2] / "evals" / "dev"
STATS = RunStats(models=["m"], input_tokens=1, output_tokens=1, cost_usd=0.1, latency_seconds=1)
VOLTS_480 = MeasurementBasis(voltage_v=480, frequency_hz=60)
SCCR = "Assembly SCCR | 100 kA rms symmetrical at 480 V AC, 60 Hz"


class FakeLLM:
    """Answers from a dict of requirement ID -> Proposal."""

    def __init__(self, answers=None, fail=()):
        self.answers, self.fail, self.items = answers or {}, fail, {}

    def complete_batches(self, *, items, **_):
        self.items = items
        out = []
        for rid in items:
            if rid in self.fail:
                error = ErrorDetail(code=ErrorCode.LLM_UNAVAILABLE, message="quota", trace_id="t")
                out.append(BatchResult([rid], Failure(error=error)))
                continue
            results = [self.answers[rid]] if rid in self.answers else []
            value = BatchOutput[P](items=[BatchItem[P](id=rid, results=results)])
            out.append(BatchResult([rid], LLMResponse(value, STATS, 1, False)))
        return out


def submittal(case="01-baseline", name="submittal.pdf", document_id="sub"):
    doc, _, _ = parse_document(DEV / case / name, DocumentType.SUBMITTAL)
    record = DocumentRecord(
        document_id=document_id,
        project_id="p",
        vendor_id="v",
        document_type=DocumentType.SUBMITTAL,
        sha256=doc.sha256,
        filename=name,
        page_count=len(doc.pages),
        parser_version="1",
        ingested_at=datetime.now(UTC),
    )
    return record, doc


def req(rid, kind, text, subject, **value):
    stated = StatedValue(**value) if value else None
    return Requirement(
        requirement_id=rid,
        spec_document_id="spec",
        kind=kind,
        subject=subject,
        text=text,
        value=stated,
        comparator="minimum" if kind == "numeric" else None,
        evidence=Evidence(document_id="spec", page=3, quote=text, verified=True),
        confidence=1,
        needs_human_review=False,
    )


SCCR_REQ = req(
    "2.2.1-c",
    "numeric",
    "Short-circuit current rating: 100000 rms symmetrical amperes",
    "assembly short-circuit current rating",
    value_min=100000,
    unit="A",
)
WITHSTAND_REQ = req(
    "2.2.1-g",
    "numeric",
    "short-time withstand current must be at least 100 kA rms symmetrical at 480 V AC, "
    "60 Hz, for 0.5 seconds.",
    "short-time withstand",
    value_min=100,
    unit="kA",
    basis=MeasurementBasis(voltage_v=480, frequency_hz=60, current_type="ac", duration_s=0.5),
)
RACKING_REQ = req("2.2.6-a", "feature", "Provide a remote racking mechanism", "remote racking")
TESTS_REQ = req("1.4-sd06-design-tests", "document", "Switchgear Design Tests; G, AE", "tests")


def sccr(quote=SCCR, value=100, unit="kA", **kw):
    return P(found=True, candidate="c1", quote=quote, value_min=value, value_max=value,
             unit=unit, voltage_v=480, **kw)  # fmt: skip


def check(requirements, answers=None, docs=None, fail=(), **kw):
    rs = RequirementSet(
        run_id="r",
        trace_id="t",
        stats=STATS,
        spec_document_id="spec",
        requirements=requirements,
    )
    llm = FakeLLM(answers, fail)
    result = check_compliance(rs, docs or [submittal()], llm, project_defaults=VOLTS_480, **kw)
    if isinstance(result, Failure):
        return result, [], llm
    report, warnings = result
    return {f.requirement_id: f for f in report.findings}, warnings, llm


def test_numeric_complies_with_table_row_cited():
    found, _, llm = check([SCCR_REQ], {"2.2.1-c": sccr()})
    f = found["2.2.1-c"]
    assert f.status is FindingStatus.COMPLIES and f.decided_by == "validator"
    assert f.validation.outcome == "pass" and not f.needs_human_review
    evidence = f.submittal_evidence[0]
    assert evidence.verified and evidence.page == 1 and evidence.table_ref.row is not None
    assert "Assembly SCCR" in llm.items["2.2.1-c"]  # the passage reached the LLM


def test_low_rating_deviates_and_becomes_an_action():
    quote = SCCR.replace("100", "65")
    found, _, _ = check([SCCR_REQ], {"2.2.1-c": sccr(quote, 65)}, [submittal("02-wrong-rating")])
    assert found["2.2.1-c"].status is FindingStatus.DEVIATES


@pytest.mark.parametrize(
    ("case", "unit", "value", "quote"),
    [
        ("07-kaic", "kAIC", 65, "Breaker interrupting rating | 65 kAIC rms symmetrical"),
        ("08-amperes", "A", 65000, "Breaker interrupting rating | 65,000 A rms symmetrical"),
    ],
)
def test_unit_variants_deviate(case, unit, value, quote):
    rating = req(
        "2.2.3-a",
        "numeric",
        "short-circuit current rating of 100000 rms amperes symmetrical at 480 volts.",
        "breaker interrupting rating",
        value_min=100000,
        unit="A",
    )
    record, doc = submittal(case)
    page = doc.pages[0].normalized_text
    line = next(x for x in page.splitlines() if x.startswith("Breaker interrupting"))
    found, _, _ = check([rating], {"2.2.3-a": sccr(line, value, unit)}, [(record, doc)])
    assert quote.split("|")[1].split()[0] in line
    assert found["2.2.3-a"].status is FindingStatus.DEVIATES


def test_invented_quote_is_dropped():
    proposal = sccr(SCCR.replace("100 kA", "150 kA"), 150)
    found, _, _ = check([SCCR_REQ], {"2.2.1-c": proposal})
    f = found["2.2.1-c"]
    assert f.status is FindingStatus.INSUFFICIENT_DATA and not f.submittal_evidence
    assert f.needs_human_review and "dropped" in f.review_hint


def test_not_found_is_missing_with_every_page_searched():
    record, doc = submittal("05-missing-feature")
    found, _, _ = check([RACKING_REQ], {"2.2.6-a": P(found=False)}, [(record, doc)])
    f = found["2.2.6-a"]
    assert f.status is FindingStatus.MISSING and f.decided_by == "validator"
    assert [p.page for p in f.pages_searched] == [p.page for p in doc.pages]
    assert f.needs_human_review and "submittal.pdf p1" in f.review_hint


def test_feature_is_decided_from_a_verified_quote_and_reviewed():
    quote = "Remote racking | Provided, operable from at least 20 feet away"
    proposal = P(found=True, candidate="c1", quote=quote, feature_stated=True)
    found, _, _ = check([RACKING_REQ], {"2.2.6-a": proposal})
    f = found["2.2.6-a"]
    assert f.status is FindingStatus.COMPLIES and f.decided_by == "llm_verified_quote"
    assert f.validation is None and f.needs_human_review


def test_document_found_in_a_second_submittal():
    docs = [submittal(), submittal(name="design_tests.pdf", document_id="tests")]
    proposal = P(found=True, candidate="c9", quote="Design test report supplied",
                 feature_stated=True)  # fmt: skip
    found, warnings = check_completeness(
        RequirementSet(run_id="r", trace_id="t", stats=STATS, spec_document_id="spec",
                       requirements=[SCCR_REQ, TESTS_REQ]),
        docs,
        FakeLLM({TESTS_REQ.requirement_id: proposal}),
    )  # fmt: skip
    assert [f.requirement_id for f in found] == [TESTS_REQ.requirement_id]
    assert found[0].status is FindingStatus.COMPLIES
    assert found[0].submittal_evidence[0].document_id == "tests"
    assert "away from the passage" in found[0].review_hint  # unknown candidate id


def test_withstand_class_guard_and_duration_basis():
    sccr_row = sccr()
    found, _, _ = check([WITHSTAND_REQ], {"2.2.1-g": sccr_row})
    assert found["2.2.1-g"].status is FindingStatus.NOT_COMPARABLE

    record, doc = submittal("04-duration-basis")
    text = " ".join(doc.pages[0].normalized_text.split())
    start = text.index("Short-time withstand")
    quote = text[start : text.index("seconds", start) + len("seconds")]
    proposal = sccr(quote, rating_label="Short-time withstand", duration_s=1)
    found, _, _ = check([WITHSTAND_REQ], {"2.2.1-g": proposal}, [(record, doc)])
    f = found["2.2.1-g"]
    assert f.status is FindingStatus.NOT_COMPARABLE and "duration" in f.validation.reason
    assert f.needs_human_review


def test_quantity_types():
    assert quantity_type(SCCR_REQ) == "short_circuit_current"
    assert quantity_type(WITHSTAND_REQ) == "short_time_withstand"
    assert quantity_type(RACKING_REQ) == "basis_independent"


def test_llm_failure():
    result, _, _ = check([SCCR_REQ], fail={"2.2.1-c"})
    assert isinstance(result, Failure)
    found, warnings, _ = check([SCCR_REQ, RACKING_REQ], {"2.2.1-c": sccr()}, fail={"2.2.6-a"})
    assert list(found) == ["2.2.1-c"]
    assert warnings[-1].affected_requirement_ids == ["2.2.6-a"]


def test_ocr_evidence_needs_review():
    doc = ParsedDocument.model_validate(
        {
            "sha256": "b" * 64,
            "parser_version": "1",
            "parser_config_hash": "c",
            "pages": [{"page": 1, "normalized_text": SCCR, "used_ocr": True}],
        }
    )
    record = submittal()[0].model_copy(update={"sha256": "b" * 64})
    found, _, _ = check([SCCR_REQ], {"2.2.1-c": sccr()}, [(record, doc)])
    f = found["2.2.1-c"]
    assert f.status is FindingStatus.COMPLIES and f.submittal_evidence[0].used_ocr
    assert f.needs_human_review and "OCR" in f.review_hint


def test_table_conflict_warns_and_needs_review(monkeypatch, tmp_path):
    record, doc = submittal()
    conflict = Warn(code=ErrorCode.TABLE_EXTRACTION_CONFLICT, message="differ")
    import procurement_core.ingest.docling_parser as docling

    monkeypatch.setattr(docling, "second_opinion", lambda path, page: doc.pages[0])
    monkeypatch.setattr(pipeline, "find_conflicts", lambda *a: [conflict])
    path = DEV / "01-baseline" / "submittal.pdf"
    found, warnings, _ = check([SCCR_REQ], {"2.2.1-c": sccr()}, [(record, doc)],
                               paths={"sub": path})  # fmt: skip
    f = found["2.2.1-c"]
    assert conflict in warnings and f.needs_human_review and "TABLE_EXTRACTION" in f.review_hint


def test_project_defaults_from_spec():
    def spec(*texts):
        return ParsedDocument.model_validate(
            {"sha256": "c" * 64, "parser_version": "1", "parser_config_hash": "c",
             "pages": [{"page": i, "normalized_text": t} for i, t in enumerate(texts, 1)]}
        )  # fmt: skip

    found = defaults.from_spec(spec("intro", "System: 480Y/277 V, three-phase, 60 Hz"))
    assert found.basis.voltage_v == 480 and found.basis.frequency_hz == 60
    assert "page 2" in found.source
    assert defaults.from_spec(spec("480Y/277 V", "208Y/120 V")) is None
    assert defaults.from_spec(spec("no voltage")) is None


def test_confidence_is_a_weighted_mean():
    s = confidence.signal
    score = confidence.score([s("a", 1, 3, "r"), s("b", 0, 1, "r")])
    assert score.score == 0.75
    assert confidence.needs_review(score, FindingStatus.COMPLIES)
    high = confidence.score([s("a", 1, 1, "r")])
    assert not confidence.needs_review(high, FindingStatus.COMPLIES)
    assert confidence.needs_review(high, FindingStatus.MISSING)
