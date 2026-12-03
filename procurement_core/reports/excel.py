"""Excel exports."""

from pathlib import Path

from procurement_core.schemas.bids import LeveledComparison
from procurement_core.schemas.findings import ComplianceReport


def write_leveling_sheet(comparison: LeveledComparison, path: Path) -> None:
    """Write the bid comparison. Must neutralize formula text."""
    raise NotImplementedError


def write_compliance_matrix(report: ComplianceReport, path: Path) -> None:
    """Write the compliance matrix. Must neutralize formula text."""
    raise NotImplementedError
