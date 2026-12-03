"""Confidence from evidence signals."""

from procurement_core.schemas.common import Confidence, ConfidenceSignal
from procurement_core.schemas.findings import FindingStatus


def score(signals: list[ConfidenceSignal]) -> Confidence:
    """Combine weighted evidence signals."""
    raise NotImplementedError


def needs_review(confidence: Confidence, status: FindingStatus) -> bool:
    """Apply the thresholds tuned on the dev set."""
    raise NotImplementedError
