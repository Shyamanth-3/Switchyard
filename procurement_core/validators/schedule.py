"""Date math. Specialists call validate_need_by with their selected forecast date."""

from datetime import date, timedelta
from math import ceil

from procurement_core.schemas.bids import ClockStart, LeadTime
from procurement_core.validators.base import ValidationResult


def arrival_window(
    lead_time: LeadTime, order_date: date | None, submittal_approval: date | None
) -> tuple[date, date] | None:
    """Return the stated window on a calendar, rounding fractional days up."""
    start = {
        ClockStart.ARO: order_date,
        ClockStart.APPROVED_SUBMITTALS: submittal_approval,
    }.get(lead_time.clock_start)
    if start is None:
        return None
    try:
        return (
            start + timedelta(days=ceil(lead_time.min_weeks * 7)),
            start + timedelta(days=ceil(lead_time.max_weeks * 7)),
        )
    except OverflowError:
        return None


def validate_need_by(
    lead_time: LeadTime,
    need_by: date,
    order_date: date | None,
    submittal_approval: date | None,
    *,
    forecast_date: date,
) -> ValidationResult:
    """Compare the caller's forecast date to the deadline, including the bid window."""
    window = arrival_window(lead_time, order_date, submittal_approval)
    clock = {
        ClockStart.ARO: "after receipt of order",
        ClockStart.APPROVED_SUBMITTALS: "after approved submittals",
        ClockStart.OTHER: "from an unspecified alternate milestone",
        ClockStart.NOT_STATED: "with no stated start milestone",
    }[lead_time.clock_start]
    stated = f"{lead_time.min_weeks:g} to {lead_time.max_weeks:g} weeks {clock}"
    detail = (
        f"{window[0]} to {window[1]} ({stated})"
        if window
        else (f"calendar dates unavailable ({stated})")
    )
    if window is None:
        outcome = "insufficient_data"
        reason = "The lead-time start or calendar window could not be established."
    elif forecast_date < window[0]:
        outcome = "insufficient_data"
        reason = "The forecast is inconsistent with stated lead time."
    else:
        timely = forecast_date <= need_by
        outcome = "pass" if timely else "fail"
        relation = "on or before" if timely else "after"
        reason = f"Forecast {forecast_date} is {relation} {need_by}."
    return ValidationResult(
        outcome=outcome,
        reason=f"{reason} Bid window: {detail}.",
        required=str(need_by),
        provided=str(forecast_date),
    )
