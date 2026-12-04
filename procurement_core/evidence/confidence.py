"""Confidence from evidence signals, never from the model rating itself.

Each signal is a value in [0, 1] with a weight. The score is their weighted mean. Weights are
published in the README; the review threshold is tuned on evals/dev.
"""

from procurement_core.schemas.common import Confidence, ConfidenceSignal
from procurement_core.schemas.findings import FindingStatus

# Below this a decided finding goes to a human even with no specific reason.
REVIEW_THRESHOLD = 0.8
# A human should look at every abstention or absence: the documents did not settle it.
ALWAYS_REVIEW = frozenset(
    {FindingStatus.MISSING, FindingStatus.NOT_COMPARABLE, FindingStatus.INSUFFICIENT_DATA}
)


def signal(name: str, value: float, weight: float, reason: str) -> ConfidenceSignal:
    return ConfidenceSignal(name=name, value=value, weight=weight, reason=reason)


def score(signals: list[ConfidenceSignal]) -> Confidence:
    """Combine weighted evidence signals."""
    total = sum(s.weight for s in signals)
    value = sum(s.value * s.weight for s in signals) / total if total else 0.0
    return Confidence(score=round(value, 4), signals=signals)


def needs_review(confidence: Confidence, status: FindingStatus) -> bool:
    """Apply the thresholds tuned on the dev set."""
    return status in ALWAYS_REVIEW or confidence.score < REVIEW_THRESHOLD
