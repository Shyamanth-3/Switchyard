"""Specialists call these decision functions with evidence-backed commercial inputs."""

from datetime import date, timedelta

from procurement_core.schemas.bids import CitedTerm, Exclusion, PriceValidity, ScopeItem
from procurement_core.validators.base import ValidationResult


def validate_price_validity(
    validity: PriceValidity | None, bid_date: date | None, needed_on: date
) -> ValidationResult:
    """Check whether the offered price holds through the needed date."""
    required = str(needed_on)
    expiry = validity.valid_until if validity else None
    if validity and validity.valid_days is not None and bid_date is not None:
        try:
            derived = bid_date + timedelta(days=validity.valid_days)
        except OverflowError:
            derived = None
        if expiry is not None and expiry != derived:
            return ValidationResult(
                outcome="insufficient_data",
                reason="The stated expiry and the validity period disagree.",
                required=required,
            )
        expiry = derived
    if expiry is None:
        return ValidationResult(
            outcome="insufficient_data",
            reason="An expiry date or a validity period with a bid date is needed.",
            required=required,
        )
    if bid_date is not None and (expiry < bid_date or needed_on < bid_date):
        return ValidationResult(
            outcome="not_comparable",
            reason="The expiry or needed date precedes the bid date.",
            required=required,
            provided=str(expiry),
        )
    valid = expiry >= needed_on
    return ValidationResult(
        outcome="pass" if valid else "fail",
        reason=f"The price {'holds through' if valid else 'expires before'} {needed_on} "
        f"(stated or calculated expiry {expiry}).",
        required=required,
        provided=str(expiry),
    )


def validate_term(required: str, provided: CitedTerm | None) -> ValidationResult:
    """Check literal freight or payment terms without inferring equivalence."""
    offered = provided.text if provided else None
    if not required.strip() or not offered:
        outcome, reason = "insufficient_data", "The required or offered term is missing."
    elif " ".join(required.lower().split()) == " ".join(offered.lower().split()):
        outcome, reason = "pass", "The offered term matches the required term."
    else:
        outcome, reason = "not_comparable", "The terms differ. Check their scope and obligations."
    return ValidationResult(outcome=outcome, reason=reason, required=required, provided=offered)


def validate_exclusions(item: ScopeItem, exclusions: list[Exclusion]) -> ValidationResult:
    """Flag explicit exclusions linked to the required scope item."""
    matched = next((e for e in exclusions if e.scope_item_id == item.scope_item_id), None)
    if matched is not None:
        return ValidationResult(
            outcome="fail",
            reason="The bid explicitly excludes this required scope item.",
            required=item.description,
            provided=matched.description,
        )
    return ValidationResult(
        outcome="insufficient_data",
        reason="No linked exclusion establishes whether the bid includes this scope item.",
        required=item.description,
    )
