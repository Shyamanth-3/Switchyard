"""Workflow state."""

from typing import TypedDict

from procurement_core.schemas.bids import LeveledComparison
from procurement_core.schemas.common import Warning
from procurement_core.schemas.findings import ComplianceReport, ReviewDecision
from procurement_core.schemas.requirements import RequirementSet
from procurement_core.schemas.risk import RiskReport
from procurement_core.schemas.service import ReviewPackageRequest


class PackageState(TypedDict, total=False):
    request: ReviewPackageRequest
    requirements: RequirementSet
    comparison: LeveledComparison
    compliance: list[ComplianceReport]
    risk: RiskReport
    decisions: list[ReviewDecision]
    warnings: list[Warning]
