"""Draft clarification emails, from templates. Never sent."""

from procurement_core.schemas.bids import Bid
from procurement_core.schemas.findings import ComplianceReport
from procurement_core.schemas.service import DraftEmail


def draft_deviation_email(vendor_id: str, report: ComplianceReport) -> DraftEmail | None:
    """Draft questions about deviations, or None if there are none."""
    raise NotImplementedError


def draft_exclusion_email(bid: Bid) -> DraftEmail | None:
    """Draft questions about exclusions, or None if there are none."""
    raise NotImplementedError
