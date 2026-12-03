"""Price validity, freight, payment terms and exclusions."""

from datetime import date

from procurement_core.schemas.bids import CitedTerm, Exclusion, PriceValidity, ScopeItem
from procurement_core.validators.base import ValidationResult


def validate_price_validity(
    validity: PriceValidity | None, bid_date: date | None, needed_on: date
) -> ValidationResult:
    """Check that the price still holds on the needed date."""
    raise NotImplementedError


def validate_term(required: str, provided: CitedTerm | None) -> ValidationResult:
    """Compare freight or payment terms without guessing equivalence."""
    raise NotImplementedError


def validate_exclusions(item: ScopeItem, exclusions: list[Exclusion]) -> ValidationResult:
    """Check whether a required scope item is excluded."""
    raise NotImplementedError
