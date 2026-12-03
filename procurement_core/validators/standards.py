"""Exact or curated standard matches only."""

from procurement_core.schemas.requirements import Requirement, StatedValue
from procurement_core.validators.base import ValidationResult


def validate_standard(requirement: Requirement, provided: StatedValue) -> ValidationResult:
    """Match exactly or by a curated entry, otherwise insufficient_data."""
    raise NotImplementedError
