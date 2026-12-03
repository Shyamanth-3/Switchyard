"""Minimum, maximum, range and tolerance checks."""

from procurement_core.schemas.requirements import Requirement, StatedValue
from procurement_core.validators.base import ValidationResult


def validate_numeric(requirement: Requirement, provided: StatedValue) -> ValidationResult:
    """Compare a stated value. A different basis is never pass or fail."""
    raise NotImplementedError
