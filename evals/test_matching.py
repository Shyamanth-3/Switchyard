"""Rules for matching extracted requirements to the answer key."""

import json
import re

import pytest

from evals.matching import match_requirements
from evals.models import GroundTruth, Prediction
from evals.run_eval import evaluate
from evals.test_dataset import cases
from procurement_core.schemas.common import Failure, Success
from procurement_core.schemas.requirements import Requirement

QUOTE = "short-circuit current rating of 100000 rms amperes symmetrical at 480 volts."


def req(rid, quote=QUOTE, value=None):
    return Requirement(
        requirement_id=rid,
        spec_document_id="spec",
        kind="numeric" if value else "feature",
        subject="rating",
        text=quote,
        comparator="minimum" if value else None,
        value={"value_min": value[0], "value_max": value[0], "unit": value[1]} if value else None,
        evidence={"document_id": "spec", "page": 1, "quote": quote, "verified": True},
        confidence=1,
        needs_human_review=False,
    )


def ids(keys, items):
    return {items[i].requirement_id: key for i, key in match_requirements(keys, items).items()}


def test_exact_id():
    assert ids([req("2.2.3-a")], [req("2.2.3-a")]) == {"2.2.3-a": "2.2.3-a"}


def test_prefix_match_stops_at_hyphen():
    assert ids([req("2.2.3-a")], [req("2.2.3-a-2")]) == {"2.2.3-a-2": "2.2.3-a"}
    assert ids([req("2.2.3-a")], [req("2.2.3-ab"), req("2.2.3-b"), req("2.2.3")]) == {}


@pytest.mark.parametrize(("quote", "matched"), [("a b c x y", True), ("a b x y z", False)])
def test_overlap_threshold(quote, matched):
    assert bool(ids([req("1-a", "a b c d e")], [req("1-a", quote)])) is matched


def test_overlap_uses_the_shorter_quote():
    assert ids([req("1-a", "a b c d e f g h i j")], [req("1-a", "a b c")])


def test_quote_case_spacing_dashes_and_ligatures_are_unified():
    assert ids([req("1-a", "final short-time rating")], [req("1-a", "ﬁnal  SHORT–TIME\nrating")])


@pytest.mark.parametrize(
    ("quote", "matched"),
    [
        (QUOTE, True),
        (QUOTE.replace("100000 rms amperes", "100,000 A"), True),
        (QUOTE.replace("100000 rms amperes", "100 kA"), True),
        (QUOTE.replace("100000 rms amperes", "100kAIC"), True),
        (QUOTE.replace("100000 rms amperes", "65 kA"), False),
        (QUOTE.replace("100000 rms amperes", "100 A"), False),
        (QUOTE.replace("100000 rms amperes", "rms amperes"), False),
        (QUOTE.replace("100000 rms amperes", "1100000 rms amperes"), False),
        (QUOTE.replace("100000 rms amperes", "100000 volts amperes"), False),
    ],
)
def test_scored_value_must_be_in_quote(quote, matched):
    assert bool(ids([req("2.2.3-a", value=(100, "kA"))], [req("2.2.3-a", quote)])) is matched


def test_highest_overlap_wins_even_over_exact_id():
    items = [req("1-a", "a b c x y"), req("1-a-2", "a b c d e")]
    assert ids([req("1-a", "a b c d e")], items) == {"1-a-2": "1-a"}


@pytest.mark.parametrize(
    ("found", "winner"),
    [
        (["1-a-1", "1-a"], "1-a"),
        (["1-a-10", "1-a-2"], "1-a-2"),
        (["1-a-x", "1-a-3"], "1-a-3"),
    ],
)
def test_ties_prefer_exact_then_lower_part(found, winner):
    assert ids([req("1-a")], [req(rid) for rid in found]) == {winner: "1-a"}


def test_one_to_one():
    result = match_requirements([req("2"), req("2-a")], [req("2-a")])
    assert result == {0: "2-a"}


def test_report_counts_unscored_and_remaps_findings():
    truth = GroundTruth.model_validate_json(cases()[0].read_text(encoding="utf-8"))
    first, *rest = truth.requirements.requirements
    renamed = first.model_copy(update={"requirement_id": first.requirement_id + "-1"})
    extra = first.model_copy(update={"requirement_id": "9.9-z", "paragraph": "9.9"})
    findings = [f for f in truth.compliance.findings if f.requirement_id == first.requirement_id]
    found = [f.model_copy(update={"requirement_id": renamed.requirement_id}) for f in findings]
    found += [f.model_copy(update={"requirement_id": "9.9-z"}) for f in findings]

    def adapter(_request):
        return Success(data=Prediction(requirements=[renamed, extra], findings=found))

    metrics = evaluate([cases()[0]], adapter)
    counts = {"matched": 1, "missed": len(rest), "unscored": 1}
    assert metrics["extraction"] == {
        "overall": counts,
        "per_case": {truth.input.case_id: counts},
    }
    assert metrics["compliance"]["answered_items"] == 1
    assert metrics["compliance"]["accuracy_on_answered_items"] == 1


def test_key_matches_itself_and_failures_miss_everything():
    truth = GroundTruth.model_validate_json(cases()[0].read_text(encoding="utf-8"))
    keys = truth.requirements.requirements
    assert len(match_requirements(keys, keys)) == len(keys)

    def failed(_request):
        return Failure(error={"code": "TIMEOUT", "message": "x", "trace_id": "t"})

    counts = {"matched": 0, "missed": len(keys), "unscored": 0}
    assert evaluate([cases()[0]], failed)["extraction"]["overall"] == counts


@pytest.mark.parametrize("path", cases(), ids=lambda p: p.parent.name)
def test_key_ids_follow_the_id_rules(path):
    rule = re.compile(r"\d+(\.\d+)*(-[a-z](-[1-9]\d*)?|-[1-9]\d*|(-[a-z0-9]+)+)?")
    data = json.loads(path.read_text(encoding="utf-8"))
    for item in data["requirements"]["requirements"]:
        assert rule.fullmatch(item["requirement_id"])
    assert "1.4-sd06-switchgear-design-tests" in data["input"]["scored_requirement_ids"]
