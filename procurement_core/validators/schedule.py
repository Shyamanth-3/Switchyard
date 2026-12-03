"""Date math and lead-time clock start."""

from datetime import date

from procurement_core.schemas.bids import LeadTime
from procurement_core.validators.base import ValidationResult


def arrival_window(
    lead_time: LeadTime, order_date: date | None, submittal_approval: date | None
) -> tuple[date, date] | None:
    """Return earliest and latest arrival, or None if the clock start is unknown."""
    raise NotImplementedError


def validate_need_by(
    lead_time: LeadTime,
    need_by: date,
    order_date: date | None,
    submittal_approval: date | None,
) -> ValidationResult:
    """Check arrival against the need-by date."""
    raise NotImplementedError
