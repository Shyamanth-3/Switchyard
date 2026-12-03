"""Unit conversion and measurement-basis checks."""

from procurement_core.schemas.requirements import MeasurementBasis, StatedValue
from procurement_core.validators.base import ValidationResult


def to_unit(value: StatedValue, unit: str) -> StatedValue | None:
    """Convert units, or return None if they are incompatible."""
    raise NotImplementedError


def compare_basis(
    required: MeasurementBasis, provided: MeasurementBasis
) -> ValidationResult | None:
    """Return not_comparable or insufficient_data, or None when the bases match."""
    raise NotImplementedError
