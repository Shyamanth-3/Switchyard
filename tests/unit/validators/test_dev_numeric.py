"""Check validators with independently read ratings from the dev answer-key quotes."""

import json
import os
import re
from collections import Counter
from pathlib import Path

import pytest

from procurement_core.schemas.common import Evidence
from procurement_core.schemas.requirements import MeasurementBasis, Requirement, StatedValue
from procurement_core.validators.numeric import validate_numeric

_TYPES = {
    "assembly sccr": ("short_circuit_current", "assembly SCCR"),
    "short-time withstand": ("short_time_withstand", "short-time withstand"),
    "breaker interrupting rating": ("interrupting_current", "breaker interrupting"),
}
_RATING = re.compile(r"(\d[\d,]*)(?:[-–](\d[\d,]*))? (kAIC|kA|A)\b")
_BASIS = {
    "voltage_v": r"\bat (\d+(?:\.\d+)?) V\b",
    "frequency_hz": r"\b(\d+(?:\.\d+)?) Hz\b",
    "duration_s": r"\bfor (\d+(?:\.\d+)?) seconds?\b",
}


def _read_offer(quote: str) -> tuple[str, StatedValue]:
    label, text = quote.split(" | ", 1)
    quantity, rating_type = _TYPES[label.casefold()]
    match = _RATING.match(text)
    assert match is not None, quote
    low, high, unit = match.groups()
    basis = {
        field: float(found[1])
        for field, pattern in _BASIS.items()
        if (found := re.search(pattern, text))
    }
    current = re.search(r"\bV (AC|DC)\b", text)
    return quantity, StatedValue(
        value_min=int(low.replace(",", "")),
        value_max=int((high or low).replace(",", "")),
        unit=unit,
        basis=MeasurementBasis(
            **basis, rating_term=rating_type, current_type=current[1].lower() if current else None
        ),
    )


def test_dev_numeric_decisions():
    override = os.environ.get("CX2_EVAL_DEV")
    root = Path(override) if override else Path("evals/dev")
    paths = sorted(root.glob("*/ground_truth.json"))
    if not paths and not override:
        pytest.skip("Dev fixtures are available on main. Set CX2_EVAL_DEV to their directory.")
    counts = Counter()
    mismatches = []
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        requirements = {
            item["requirement_id"]: Requirement.model_validate(item)
            for item in data["requirements"]["requirements"]
            if item["kind"] == "numeric"
        }
        for finding in data["compliance"]["findings"]:
            if finding["requirement_kind"] != "numeric":
                continue
            [reference] = finding["submittal_evidence"]
            evidence = Evidence.model_validate(reference)
            quantity, offered = _read_offer(evidence.quote)
            result = validate_numeric(
                requirements[finding["requirement_id"]],
                offered,
                quantity_type=quantity,
                provided_evidence=evidence,
            )
            counts[result.outcome.value] += 1
            expected = finding["validation"]["outcome"]
            if result.outcome != expected:
                mismatches.append(
                    f"{finding['finding_id']}: expected {expected}, got {result.outcome}: "
                    f"{result.reason}"
                )
    print(f"{sum(counts.values())} numeric checks: {dict(counts)}, {len(mismatches)} mismatches")
    assert sum(counts.values()) == 51
    assert not mismatches, "\n".join(mismatches)
