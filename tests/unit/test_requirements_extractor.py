import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from procurement_core.evidence.verify import quote_exists
from procurement_core.ingest.normalize import normalize_text
from procurement_core.llm.client import BatchItem, BatchOutput, BatchResult, LLMResponse
from procurement_core.schemas.common import ErrorCode, ErrorDetail, Failure, RunStats
from procurement_core.schemas.documents import DocumentRecord, DocumentType, ParsedDocument
from procurement_core.schemas.requirements import Comparator
from procurement_core.specialists.requirements_extractor import limits, pipeline
from procurement_core.specialists.requirements_extractor.pipeline import (
    ExtractedRequirement as X,
)
from procurement_core.specialists.requirements_extractor.pipeline import extract_requirements
from procurement_core.specialists.requirements_extractor.sections import split_units

FIXTURES = Path(__file__).parents[1] / "fixtures" / "project_alpha"

RECORD = DocumentRecord(
    document_id="spec",
    project_id="p",
    document_type=DocumentType.SPEC,
    sha256="a" * 64,
    filename="s.pdf",
    page_count=1,
    parser_version="1",
    ingested_at=datetime.now(UTC),
)
STATS = RunStats(models=["m"], input_tokens=1, output_tokens=1, cost_usd=0.1, latency_seconds=1)


class FakeLLM:
    """Answers from a dict of unit ID -> results."""

    def __init__(self, answers=None, fail=()):
        self.answers, self.fail, self.items = answers or {}, fail, {}

    def complete_batches(self, *, items, **_):
        self.items = items
        out = []
        for uid in items:
            if uid in self.fail:
                error = ErrorDetail(
                    code=ErrorCode.LLM_UNAVAILABLE, message="no quota", trace_id="t"
                )
                out.append(BatchResult([uid], Failure(error=error)))
                continue
            value = BatchOutput[X](items=[BatchItem[X](id=uid, results=self.answers.get(uid, []))])
            out.append(BatchResult([uid], LLMResponse(value, STATS, 1, False)))
        return out


@pytest.fixture(autouse=True)
def no_trace_files(monkeypatch):
    monkeypatch.setattr(pipeline, "trace", lambda *a, **k: None)


def pdf(*pages, **page_fields):
    return ParsedDocument.model_validate(
        {
            "sha256": "a" * 64,
            "parser_version": "1",
            "parser_config_hash": "c",
            "pages": [
                {"page": i, "normalized_text": t} | page_fields for i, t in enumerate(pages, 1)
            ],
        }
    )


def run(doc, answers=None, fail=()):
    result, warnings = extract_requirements(RECORD, doc, FakeLLM(answers, fail))
    return {r.requirement_id: r for r in result.requirements}, warnings, result


def num(quote, **kw):
    return X(**{"quote": quote, "subject": "s", "kind": "numeric", "comparator": "minimum"} | kw)


BODY = "PART 2   PRODUCTS\n2.1   PUMP\n"


def test_toc_notes_headers_and_parts_are_skipped():
    doc = pdf(
        "PART 1   GENERAL\n1.1   SUBMITTALS\nPART 2   PRODUCTS\n2.1   PUMP\n"
        "PART 1   GENERAL\n1.1   SUBMITTALS\nSD-02 Shop Drawings\nPump Drawings; G\n"
        "1.2   WARRANTY\nFive years.\n"
        "PART 2   PRODUCTS\n2.1   PUMP\n**************\nNOTE:  Pick one.\na. Not real.\n"
        "**************\nSECTION 22 11 23  Page 4\nProvide a pump\n7.6.1.2 C. not a heading\n"
        "PART 3   EXECUTION\n3.1   INSTALLATION\nInstall it.\n"
    )
    units = split_units(doc)
    assert [u.base_id for u in units] == ["1.1-sd02-pump-drawings", "2.1-a"]
    assert units[1].text == "Provide a pump 7.6.1.2 C. not a heading"


def test_letters_lead_in_and_uppercase_lists():
    doc = pdf(
        BODY + "Provide:\na. One.\n(1) Sub.\nc. Three.\n2.2   FAN\nA. First.\na. in.\nB. Two."
    )
    assert [(u.base_id, u.text) for u in split_units(doc)] == [
        ("2.1-intro", "Provide:"),
        ("2.1-a", "a. One. (1) Sub."),
        ("2.1-c", "c. Three."),
        ("2.2-a", "A. First. a. in."),
        ("2.2-b", "B. Two."),
    ]


def test_parts_are_numbered_in_text_order():
    doc = pdf(BODY + "a. Rated at least 50 gpm at 230 volts and red.")
    found, _, _ = run(
        doc,
        {
            "2.1-a": [
                X(quote="red", subject="color", kind="feature"),
                num("Rated at least 50 gpm at 230 volts", value_min=50, unit="gpm", voltage_v=230),
            ]
        },
    )
    assert list(found) == ["2.1-a-1", "2.1-a-2"]
    r = found["2.1-a-1"]
    assert (r.value.value_min, r.value.unit, r.value.basis.voltage_v) == (50, "gpm", 230)
    assert r.paragraph == "2.1" and r.evidence.verified and not r.needs_human_review
    assert r.confidence == 1


def test_invented_quote_is_dropped_with_warning():
    found, warnings, _ = run(pdf(BODY + "a. Red."), {"2.1-a": [num("Rated 50 gpm", value_min=50)]})
    assert found == {} and warnings[0].affected_requirement_ids == ["2.1-a"]


def test_values_not_in_the_quote_are_removed_and_reviewed():
    doc = pdf(BODY + "a. Rated 50 gpm.")
    found, _, _ = run(
        doc,
        {
            "2.1-a": [
                num(
                    "Rated 50 gpm.",
                    value_min=50,
                    unit="gpm",
                    voltage_v=480,
                    current_type="ac",
                    standards=["UL 1"],
                )
            ]
        },
    )
    r = found["2.1-a"]
    assert r.value.basis.voltage_v is None and r.value.basis.current_type is None
    assert r.value.standards == [] and r.needs_human_review and "480" in r.review_hint
    assert r.confidence < 1


def test_unconfirmed_limit_is_not_kept_as_numeric():
    found, _, _ = run(
        pdf(BODY + "a. Rated fifty gpm."), {"2.1-a": [num("Rated fifty gpm.", value_min=50)]}
    )
    r = found["2.1-a"]
    assert r.kind == "qualitative" and r.needs_human_review and r.value is None


@pytest.mark.parametrize(
    ("text", "field", "value"),
    [
        ("30 ms", "duration_s", 0.03),
        ("30 cycles", "duration_s", 0.5),
        ("4.16 kV", "voltage_v", 4160),
    ],
)
def test_converted_basis_is_accepted(text, field, value):
    quote = f"Rated 50 gpm for {text}"
    found, _, _ = run(
        pdf(BODY + f"a. {quote}"), {"2.1-a": [num(quote, value_min=50, **{field: value})]}
    )
    assert getattr(found["2.1-a"].value.basis, field) == value


def test_bracketed_options_need_a_human():
    doc = pdf(BODY + "a. Rated [50][60] gpm.\n[b. Painted red.\n]2.2   FAN\nQuiet.")
    found, _, _ = run(
        doc,
        {
            "2.1-a": [num("Rated [50][60] gpm.", value_min=None)],
            "2.1-b": [X(quote="Painted red.", subject="p", kind="feature")],
            "2.2-a": [X(quote="Quiet.", subject="q", kind="feature")],
        },
    )
    assert found["2.1-a"].unresolved_options == ["[50]", "[60]"]
    assert found["2.1-a"].needs_human_review and "[50]" in found["2.1-a"].review_hint
    assert found["2.1-b"].unresolved_options and not found["2.2-a"].unresolved_options


def test_paragraph_wholly_inside_an_option():
    doc = pdf(BODY + "[\na. Red.\nb. Blue.\n]\nc. Green.")
    assert [u.optional for u in split_units(doc)] == [True, True, False]


def test_quote_over_a_page_break():
    doc = pdf(BODY + "Provide a tool to rack from 20 feet away from the", "front of the unit.")
    quote = "Provide a tool to rack from 20 feet away from the front of the unit."
    found, _, _ = run(doc, {"2.1-a": [X(quote=quote, subject="t", kind="feature")]})
    r = found["2.1-a"]
    assert r.text == quote and r.evidence.page == 1 and r.evidence.verified
    assert quote_exists(doc, r.evidence) and r.needs_human_review and r.confidence < 1


def test_word_blocks_are_cited_by_paragraph():
    doc = ParsedDocument.model_validate(
        {
            "sha256": "a" * 64,
            "parser_version": "1",
            "parser_config_hash": "c",
            "blocks": [
                {"block_id": "1", "paragraph_index": 0, "section_number": "2.1", "text": "PUMP"},
                {
                    "block_id": "2",
                    "paragraph_index": 1,
                    "section_number": "2.1",
                    "text": "Red pump.",
                },
            ],
        }
    )
    found, _, _ = run(doc, {"2.1-a": [X(quote="Red pump.", subject="p", kind="feature")]})
    r = found["2.1-a"]
    assert r.evidence.page is None and r.evidence.paragraph_ref.paragraph_index == 1


def test_failed_batches():
    doc = pdf(BODY + "a. Red.\nb. Blue.")
    answer = {"2.1-b": [X(quote="Blue.", subject="b", kind="feature")]}
    found, warnings, result = run(doc, answer, fail={"2.1-a"})
    assert list(found) == ["2.1-b"] and warnings[0].affected_requirement_ids == ["2.1-a"]
    assert result.stats.cost_usd == 0.1
    failed = extract_requirements(RECORD, doc, FakeLLM(fail={"2.1-a", "2.1-b"}))
    assert isinstance(failed, Failure)


def test_unreadable_page_and_empty_spec_warn():
    _, warnings, _ = run(pdf("", readable=False))
    assert [w.code for w in warnings] == [
        ErrorCode.PAGE_UNREADABLE,
        ErrorCode.INSUFFICIENT_EVIDENCE,
    ]


def test_ocr_lowers_confidence():
    answer = {"2.1-a": [X(quote="Red.", subject="b", kind="feature")]}
    found, _, _ = run(pdf(BODY + "Red.", used_ocr=True), answer)
    assert found["2.1-a"].needs_human_review and found["2.1-a"].confidence < 1


def test_prompt_file_exists():
    assert pipeline.PROMPT_FILE.read_text(encoding="utf-8").strip()


def test_excerpt_has_a_paragraph_for_every_answer_key_id():
    """Offline: paragraph IDs alone, before any LLM reply."""
    text = (FIXTURES / "spec_excerpt.txt").read_text(encoding="utf-8")
    ids = {u.base_id for u in split_units(pdf(text))}
    key = json.loads((FIXTURES / "answer_key.json").read_text(encoding="utf-8"))
    paragraph_ids = {k["requirement_id"] for k in key if k["kind"] != "document"}
    assert paragraph_ids <= ids


def test_unit_spelling_and_exact_limits():
    doc = pdf(BODY + "a. Rated at least 50 amperes in a box.\nb. Rated 50 gpm in a box.")
    found, _, _ = run(
        doc,
        {
            "2.1-a": [num("Rated at least 50 amperes in a box.", value_min=50, unit="A")],
            "2.1-b": [
                num(
                    "Rated 50 gpm in a box.",
                    value_min=50,
                    value_max=50,
                    unit="A",
                    comparator="equal",
                )
            ],
        },
    )
    assert found["2.1-a"].value.unit == "A" and not found["2.1-a"].needs_human_review
    b = found["2.1-b"]
    assert b.value.unit is None and "confirm the limit" in b.review_hint


def test_recorded_real_reply_covers_the_answer_key():
    """Replays the replies of the real run on this excerpt (openai/gpt-oss-120b on Groq)."""
    text = (FIXTURES / "spec_excerpt.txt").read_text(encoding="utf-8")
    reply = json.loads((FIXTURES / "model_reply.json").read_text(encoding="utf-8"))
    answers = {i["id"]: [X.model_validate(r) for r in i["results"]] for i in reply["items"]}
    found, warnings, _ = run(pdf(text), answers)
    assert warnings == [] and all(r.evidence.verified for r in found.values())

    def plain(value):
        return normalize_text(value).lower().rstrip(".")

    def match(key):
        rid, quote = key["requirement_id"], plain(key["quote"])
        for r in found.values():
            same_id = r.requirement_id == rid or r.requirement_id.startswith(rid + "-")
            same_document = key["kind"] == r.kind == "document"
            mine = plain(r.text)
            if (same_id or same_document) and (quote in mine or mine in quote):
                yield r

    key = json.loads((FIXTURES / "answer_key.json").read_text(encoding="utf-8"))
    assert [k["requirement_id"] for k in key if not list(match(k))] == []
    # The model said "equal" here; the rating rule decides.
    r = found["2.2.1-c"]
    assert r.comparator == "minimum" and not r.needs_human_review


@pytest.mark.parametrize(
    ("quote", "names", "low", "high", "proposed", "expected"),
    [
        ("Interrupting rating: 65 kA", ["interrupting rating"], 65, 65, "equal", "minimum"),
        ("Continuous current rating of 9 A", ["continuous current"], 9, 9, "maximum", "minimum"),
        ("Voltage rating: 600 V", ["Voltage rating"], 600, 600, None, "minimum"),
        ("Voltage rating: 600 V nominal", ["Voltage rating"], 600, 600, "minimum", "equal"),
        ("withstand not exceeding 9 kA", ["withstand"], 9, 9, "minimum", "maximum"),
        ("noise maximum 60 dB", ["noise"], 60, 60, "equal", "maximum"),
        ("5 V ± 10 percent", ["supply"], 5, 5, "minimum", "equal"),
        ("from at least 20 feet", ["distance"], 20, 20, "equal", "minimum"),
        ("25 to 30 ms", ["trip"], 25, 30, "range", "range"),
    ],
)
def test_limit_rules(quote, names, low, high, proposed, expected):
    comparator, rule, unsure = limits.decide(
        quote, names, low, high, proposed and Comparator(proposed)
    )
    assert comparator == expected and rule and not unsure


def test_limits_without_a_rule_go_to_a_human():
    # The size is in the same quote as a rating but is not itself a rating.
    quote = "120 Vac breaker with interrupting rating of 65 kA"
    equal = Comparator.EQUAL
    assert limits.decide(quote, ["control voltage"], 120, 120, equal)[2]
    assert limits.decide("3200 A frame", ["interrupting rating"], 1, 1, equal)[2]
    assert limits.decide("minimum 5, maximum 9", ["x"], 5, 9, equal)[2]
    assert limits.tolerance_pct("5 V ±10%") == 10


def test_rules_are_traced(monkeypatch):
    seen = {}
    monkeypatch.setattr(pipeline, "trace", lambda *a, **k: seen.update(k))
    doc = pdf(BODY + "Provide a tool that works from at least 20 feet.")
    quote = "Provide a tool that works from at least 20 feet."
    found, _, _ = run(
        doc,
        {
            "2.1-a": [
                num(quote, value_min=20, unit="feet"),
                X(quote=quote, subject="tool", kind="feature"),
            ]
        },
    )
    assert [r.kind for r in found.values()] == ["feature", "numeric"]
    assert list(found) == ["2.1-a-1", "2.1-a-2"]
    assert seen["rules"] == {"2.1-a-2": "quote_says_minimum"}
