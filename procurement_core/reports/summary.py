"""'What to do now' summary."""

from procurement_core.schemas.bids import LeveledComparison
from procurement_core.schemas.common import ActionItem
from procurement_core.schemas.findings import ComplianceReport


def summarize(result: ComplianceReport | LeveledComparison) -> list[ActionItem]:
    """Return actions, most important first."""
    raise NotImplementedError
