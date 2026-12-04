"""Score specialist output; no ground truth is passed to adapters."""

import argparse
import importlib
import json
from pathlib import Path
from time import perf_counter

from evals.citations import collect_evidence, verifies
from evals.generators.artifacts import readback
from evals.matching import match_requirements
from evals.models import GroundTruth, Prediction
from procurement_core.schemas.bids import ScopeStatus
from procurement_core.schemas.common import Failure, Success
from procurement_core.schemas.findings import FindingStatus

ROOT = Path(__file__).resolve().parents[1]


def ratio(numerator: int, denominator: int):
    return numerator / denominator if denominator else None


def score(expected: dict, predicted: dict, statuses: list[str], abstentions: set[str]) -> dict:
    """Absent predictions are false negatives; unexpected keys are false positives."""
    answered = {key: value for key, value in predicted.items() if value not in abstentions}
    correct = sum(expected.get(key) == value for key, value in answered.items())
    per_status = {}
    for status in statuses:
        tp = sum(
            expected.get(key) == status and value == status for key, value in predicted.items()
        )
        actual = sum(value == status for value in expected.values())
        emitted = sum(value == status for value in predicted.values())
        per_status[status] = {
            "precision": ratio(tp, emitted),
            "recall": ratio(tp, actual),
            "tp": tp,
            "fp": emitted - tp,
            "fn": actual - tp,
        }
    return {
        "per_status": per_status,
        "accuracy_on_answered_items": ratio(correct, len(answered)),
        "coverage": ratio(sum(key in expected for key in answered), len(expected)),
        "expected_items": len(expected),
        "answered_items": len(answered),
    }


def score_gaps(expected: dict, predicted: dict) -> dict:
    """Unpriced-gap flags per bid cell. A missing cell counts as a miss, never as correct."""
    gaps = {key for key, gap in expected.items() if gap}
    flagged = {key for key, gap in predicted.items() if gap}
    return {
        "accuracy": ratio(sum(predicted.get(k) == v for k, v in expected.items()), len(expected)),
        "precision": ratio(len(gaps & flagged), len(flagged)),
        "recall": ratio(len(gaps & flagged), len(gaps)),
        "expected_gaps": len(gaps),
    }


def unique_map(items, key, status) -> dict:
    result = {}
    for item in items:
        identity = key(item)
        if identity in result:
            raise ValueError(f"Duplicate prediction target: {identity}")
        result[identity] = status(item)
    return result


def evaluate(paths: list[Path], adapter) -> dict:
    expected, predicted, scope_expected, scope_predicted = {}, {}, {}, {}
    gaps_expected, gaps_predicted = {}, {}
    citation_count = invented = requests = 0
    extraction = {}
    failures = []
    start = perf_counter()
    for path in paths:
        truth = GroundTruth.model_validate_json(path.read_text(encoding="utf-8"))
        case_id = truth.input.case_id
        expected.update({(case_id, f.requirement_id): f.status for f in truth.compliance.findings})
        scope_expected.update(
            {(case_id, c.bid_id, c.scope_item_id): c.status for c in truth.comparison.cells}
        )
        gaps_expected.update(
            {(case_id, c.bid_id, c.scope_item_id): c.unpriced_gap for c in truth.comparison.cells}
        )
        keys = truth.requirements.requirements
        extraction[case_id] = {"matched": 0, "missed": len(keys), "unscored": 0}
        # Reopen files; stale reference text or a forged verified flag cannot validate a quote.
        reference = {did: readback(ROOT / filename) for did, filename in truth.input.files.items()}
        result = adapter(truth.input.model_copy(deep=True))
        if isinstance(result, Failure):
            failures.append({"case_id": case_id, "error": result.error.model_dump(mode="json")})
            continue
        result = Success[Prediction].model_validate(result).data
        requests += result.llm_requests
        matches = match_requirements(keys, result.requirements)
        extraction[case_id] = {
            "matched": len(matches),
            "missed": len(keys) - len(matches),
            "unscored": len(result.requirements) - len(matches),
        }
        # Findings follow their requirement; those for unscored requirements are not scored.
        target = {r.requirement_id: matches.get(i) for i, r in enumerate(result.requirements)}
        findings = [
            (f, target.get(f.requirement_id, f.requirement_id))
            for f in result.findings
            if target.get(f.requirement_id, f.requirement_id) is not None
        ]
        predicted.update(
            unique_map(
                findings,
                lambda pair, cid=case_id: (cid, pair[1]),
                lambda pair: pair[0].status,
            )
        )
        scope_predicted.update(
            unique_map(
                result.cells,
                lambda c, cid=case_id: (cid, c.bid_id, c.scope_item_id),
                lambda c: c.status,
            )
        )
        gaps_predicted.update(
            {(case_id, c.bid_id, c.scope_item_id): c.unpriced_gap for c in result.cells}
        )
        for evidence in collect_evidence(result):
            citation_count += 1
            invented += not verifies(evidence, reference)
    return {
        "cases": len(paths),
        "compliance": score(
            expected, predicted, list(FindingStatus), {"not_comparable", "insufficient_data"}
        ),
        "bid_scope": score(scope_expected, scope_predicted, list(ScopeStatus), {"unclear"}),
        "bid_unpriced_gaps": score_gaps(gaps_expected, gaps_predicted),
        "invented_citation_rate": ratio(invented, citation_count),
        "invented_citations": invented,
        "citations_checked": citation_count,
        "llm_requests_used": requests if not failures else None,
        "latency_seconds": perf_counter() - start,
        "extraction": {
            "overall": {
                name: sum(case[name] for case in extraction.values())
                for name in ("matched", "missed", "unscored")
            },
            "per_case": extraction,
        },
        "failures": failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=ROOT / "evals/dev/manifest.json")
    parser.add_argument("--adapter", default="evals.stubs:run_specialists")
    args = parser.parse_args()
    module, function = args.adapter.split(":", 1)
    adapter = getattr(importlib.import_module(module), function)
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    paths = [args.manifest.parent / name for name in manifest["cases"]]
    if len(paths) != len(set(paths)):
        raise ValueError("Duplicate case in manifest")
    metrics = evaluate(paths, adapter)
    print(json.dumps(metrics, indent=2))
    return 1 if metrics["failures"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
