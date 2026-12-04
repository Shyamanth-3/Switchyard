"""Unit and basis helpers. Specialists call decision functions such as validate_numeric."""

import re
from math import isfinite

from pint import UnitRegistry
from pint.errors import PintError

from procurement_core.schemas.requirements import MeasurementBasis, StatedValue
from procurement_core.validators.base import ValidationResult

_REGISTRY = UnitRegistry()
_RATING_DIMENSIONS = dict.fromkeys(
    ("rating_term", "test_standard", "frequency_hz", "other", "current_type"), False
)
_FAULT_DIMENSIONS = {**_RATING_DIMENSIONS, "voltage_v": False}
# Values indicate whether omission by both documents blocks comparison.
BASIS_DIMENSIONS = {
    "interrupting_current": _FAULT_DIMENSIONS,
    "short_circuit_current": _FAULT_DIMENSIONS,
    "short_time_withstand": {**_FAULT_DIMENSIONS, "duration_s": True},
    "continuous_current": _RATING_DIMENSIONS,
    "basis_independent": {},
}
_LABELS = {
    "voltage_v": "voltage",
    "current_type": "AC/DC",
    "duration_s": "duration",
    "rating_term": "rating type",
    "test_standard": "test standard",
    "frequency_hz": "frequency",
    "other": "measurement conditions",
}
_NUMBER = (
    r"[+-]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+|"
    r"[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
)
_SCALAR = re.compile(rf"\s*({_NUMBER})\s*([^0-9,]+?)\s*")
_CURRENT_SUFFIX = re.compile(r"(kA|A|kV|V)\s*(AC|DC)", re.IGNORECASE)


def _magnitude(text: str) -> float:
    return float("".join(text.replace(",", "").split()))


def _recognized_unit(text: str) -> bool:
    try:
        _REGISTRY.parse_units(_unit_parts(text)[0])
    except (PintError, ValueError, TypeError):
        return False
    return True


def _unit_parts(unit: str) -> tuple[str, str | None]:
    unit = unit.strip()
    if unit.casefold() == "kaic":
        return "kA", None
    if match := _CURRENT_SUFFIX.fullmatch(unit):
        return match[1], match[2].lower()
    return unit, None


def _from_text(value: StatedValue) -> StatedValue:
    if not (match := _SCALAR.fullmatch(value.value_text or "")):
        return value
    magnitude = _magnitude(match[1])
    if not isfinite(magnitude):
        return value
    if value.value_min is None and value.value_max is None and value.unit is None:
        return value.model_copy(
            update={"value_min": magnitude, "value_max": magnitude, "unit": match[2]}
        )
    return value


def _basis_with_unit(value: StatedValue) -> MeasurementBasis | None:
    _, current_type = _unit_parts(value.unit or "")
    if match := _SCALAR.fullmatch(value.value_text or ""):
        _, quoted_type = _unit_parts(match[2])
        if current_type and quoted_type and current_type != quoted_type:
            return None
        current_type = current_type or quoted_type
    if current_type is None:
        return value.basis
    if value.basis.current_type not in (None, current_type):
        return None
    return value.basis.model_copy(update={"current_type": current_type})


def to_unit(value: StatedValue, unit: str) -> StatedValue | None:
    """Convert an extracted quantity using Pint, retaining its measurement basis."""
    value = _from_text(value)
    basis = _basis_with_unit(value)
    source, _ = _unit_parts(value.unit or "")
    target, target_type = _unit_parts(unit)
    if not source or not target or basis is None:
        return None
    if target_type is not None and target_type != basis.current_type:
        return None
    try:
        source_unit = _REGISTRY.parse_units(source)
        target_unit = _REGISTRY.parse_units(target)
        if source_unit.dimensionality != target_unit.dimensionality:
            return None
        bounds = {
            field: _REGISTRY.Quantity(bound, source_unit).to(target_unit).magnitude
            for field in ("value_min", "value_max")
            if (bound := getattr(value, field)) is not None
        }
    except (PintError, ValueError, TypeError, ArithmeticError):
        return None
    if not all(isfinite(bound) for bound in bounds.values()):
        return None
    return value.model_copy(update={**bounds, "unit": unit, "basis": basis})


def _unstated_basis(
    required: MeasurementBasis, provided: MeasurementBasis, quantity_type: str
) -> list[str]:
    return [
        _LABELS[field]
        for field in BASIS_DIMENSIONS[quantity_type]
        if getattr(required, field) is None and getattr(provided, field) is None
    ]


def compare_basis(
    required: MeasurementBasis, provided: MeasurementBasis, quantity_type: str
) -> ValidationResult | None:
    """Return an abstention for incompatible or missing required basis information."""
    fields = BASIS_DIMENSIONS.get(quantity_type)
    if fields is None:
        return ValidationResult(
            outcome="insufficient_data", reason=f"Unknown quantity type: {quantity_type!r}."
        )
    missing = []
    unstated_mandatory = []
    missing_spec_voltage = False
    missing_spec = []
    for field, mandatory in fields.items():
        expected, offered = getattr(required, field), getattr(provided, field)
        label = _LABELS[field]
        if isinstance(expected, str):
            expected = " ".join(expected.casefold().split()) or None
        if isinstance(offered, str):
            offered = " ".join(offered.casefold().split()) or None
        if expected is None:
            if field == "voltage_v" and offered is not None:
                missing_spec_voltage = True
            if offered is not None and (mandatory or field == "rating_term"):
                missing_spec.append(label)
            if mandatory and offered is None:
                unstated_mandatory.append(label)
            continue
        if offered is None:
            missing.append(label)
        elif expected != offered:
            return ValidationResult(
                outcome="not_comparable",
                reason=f"The {label} basis differs: spec {expected}, submittal {offered}.",
            )
    if missing_spec_voltage:
        return ValidationResult(
            outcome="insufficient_data",
            reason="Spec voltage basis not stated and no project defaults.",
        )
    if missing_spec:
        return ValidationResult(
            outcome="insufficient_data",
            reason=f"The spec does not state the {' or '.join(missing_spec)} basis "
            "and no project default supplies it.",
        )
    if missing:
        return ValidationResult(
            outcome="insufficient_data",
            reason=f"The submittal doesn't state the {' or '.join(missing)} basis.",
        )
    if unstated_mandatory:
        return ValidationResult(
            outcome="insufficient_data",
            reason=f"Mandatory basis not stated in either document: "
            f"{', '.join(unstated_mandatory)}.",
        )
    return None
