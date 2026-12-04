"""Specialists call validate_numeric with the quantity type established from evidence."""

import re
from math import isclose, isfinite

from procurement_core.schemas.common import Evidence
from procurement_core.schemas.requirements import (
    Comparator,
    MeasurementBasis,
    Requirement,
    RequirementKind,
    StatedValue,
)
from procurement_core.validators.base import ValidationResult
from procurement_core.validators.units import (
    _NUMBER,
    _basis_with_unit,
    _from_text,
    _magnitude,
    _recognized_unit,
    _unit_parts,
    _unstated_basis,
    compare_basis,
    to_unit,
)

_TOLERANCE = re.compile(
    r"(?:±|\+\s*/\s*[-−]|\btolerance\s*(?:of\s+|:\s*)?)\s*(\d+(?:\.\d+)?)\s*%"
    r"|(?<![\d.])(\d+(?:\.\d+)?)\s*%\s+tolerance\b",
    re.IGNORECASE,
)
_MEASUREMENT_GROUPS = ({"rms", "peak"}, {"symmetrical", "asymmetrical"})
_MEASUREMENT = re.compile(r"\b(?:rms|peak|symmetrical|asymmetrical)\b", re.IGNORECASE)
_VOLTAGE = re.compile(
    rf"\bat\s+({_NUMBER})\s*(kilovolts?|volts?|kV|V)(?=\b|AC\b|DC\b)", re.IGNORECASE
)
_WORD = re.compile(r"\s*([^\W\d_]+|[%°]+)")
_UNIT_CONTINUATION = re.compile(r"\s*[/·*^]")
_LIMIT = re.compile(
    r"\b(?P<negated>not\s+(?!(?:more\s+than|less\s+than|exceeding)\b))?(?:(?P<upper>up\s+to|not\s+more\s+than|not\s+exceeding|"
    r"maximum|at\s+most)|(?P<upper_open>less\s+than)|"
    r"(?P<lower>at\s+least|minimum|not\s+less\s+than)|(?P<lower_open>more\s+than))"
    r"(?:\s+of)?\s*:?\s*$|\b(?P<unclear>not)\s+$",
    re.IGNORECASE,
)


def _quote_unit(tail: str, target: str) -> str | None:
    """Read up to three qualifier words before the first unit."""
    literal = re.compile(rf"\s*({re.escape(target)})(?!\w)")
    for _ in range(4):
        if match := literal.match(tail):
            return None if _UNIT_CONTINUATION.match(tail, match.end()) else match[1]
        match = _WORD.match(tail)
        if match is None or match[1].casefold() in {"at", "and", "or", "to", "for"}:
            return None
        if not _MEASUREMENT.fullmatch(match[1]) and _recognized_unit(match[1]):
            return None if _UNIT_CONTINUATION.match(tail, match.end()) else match[1]
        tail = tail[match.end() :]
    return None


def _quote_basis(basis: MeasurementBasis, evidence: Evidence | None) -> MeasurementBasis | None:
    if evidence is None or not evidence.verified:
        return basis
    conditions = {word.lower() for word in _MEASUREMENT.findall(evidence.quote)}
    if conditions:
        stated = (basis.other or "").casefold().split()
        conditions.update(word for word in stated if _MEASUREMENT.fullmatch(word))
        if any(len(conditions & group) > 1 for group in _MEASUREMENT_GROUPS):
            return None
        remainder = [word for word in stated if word not in conditions]
        basis = basis.model_copy(update={"other": " ".join([*remainder, *sorted(conditions)])})

    voltages = {
        _magnitude(number) * (1000 if unit.lower().startswith("k") else 1)
        for number, unit in _VOLTAGE.findall(evidence.quote)
    }
    if voltages:
        if len(voltages) != 1 or (basis.voltage_v is not None and basis.voltage_v not in voltages):
            return None
        voltage = voltages.pop()
        if not isfinite(voltage) or voltage <= 0:
            return None
        basis = basis.model_copy(update={"voltage_v": voltage})
    return basis


def _quoted_limit(value: StatedValue, evidence: Evidence | None) -> str | None:
    """Return the matching quantity's qualifier, or None if the value is unverified."""
    if evidence is None or not evidence.verified or not value.unit:
        return None
    unit = rf"(?:{re.escape(value.unit)}|[^\W\d_]+|%)"
    quantity = re.compile(
        rf"(?<![\w.,/])(?P<first>{_NUMBER})(?!\d|[.,]\d)"
        rf"(?:\s*(?P<first_unit>{unit})?\s*(?:[-–—]|\bto\b)\s*"
        rf"(?P<last>{_NUMBER})(?!\d|[.,]\d))?"
    )
    observed = {}
    target, _ = _unit_parts(value.unit)
    for match in quantity.finditer(evidence.quote):
        trailing_unit = _quote_unit(evidence.quote[match.end() :], value.unit)
        if trailing_unit is None:
            continue
        numbers = [match["first"], match["last"] or match["first"]]
        units = [match["first_unit"] or trailing_unit, trailing_unit]
        bounds = []
        for number, source in zip(numbers, units, strict=True):
            magnitude = _magnitude(number)
            if not isfinite(magnitude):
                return None
            converted = to_unit(StatedValue(unit=source, value_min=magnitude), target)
            if converted is None:
                break
            bounds.append(converted.value_min)
        if len(bounds) == 2:
            epsilons = tuple(0.0 if _unit_parts(source)[0] == target else 1e-12 for source in units)
            qualifier = "stated"
            if limit := _LIMIT.search(evidence.quote, 0, match.start()):
                qualifier = limit.lastgroup
                if limit["negated"] or match["last"]:
                    qualifier = "unclear"
            pair = (*bounds, qualifier)
            if pair in observed:
                epsilons = tuple(map(min, epsilons, observed[pair]))
            observed[pair] = epsilons
    if len(observed) != 1:
        return None
    (low, high, qualifier), (low_epsilon, high_epsilon) = observed.popitem()
    if value.value_min is None and value.value_max is None:
        return None
    if (value.value_min is None or value.value_max is None) and low != high:
        return None
    if all(
        extracted is None or isclose(extracted, quoted, rel_tol=epsilon)
        for extracted, quoted, epsilon in (
            (value.value_min, low, low_epsilon),
            (value.value_max, high, high_epsilon),
        )
    ):
        return qualifier
    return None


def _describe(value: StatedValue) -> str:
    if value.value_text:
        return value.value_text
    low, high = value.value_min, value.value_max
    if low == high:
        bounds = "unstated" if low is None else f"{low:g}"
    elif low is None:
        bounds = f"up to {high:g}"
    elif high is None:
        bounds = f"at least {low:g}"
    else:
        bounds = f"{low:g} to {high:g}"
    return f"{bounds} {value.unit or ''}".strip()


def validate_numeric(
    requirement: Requirement,
    provided: StatedValue,
    *,
    quantity_type: str,
    provided_evidence: Evidence | None = None,
    project_defaults: MeasurementBasis | None = None,
) -> ValidationResult:
    """Compare verified submitted bounds against the allowed bounds."""
    required_text = requirement.text
    provided = _from_text(provided)
    provided_text = _describe(provided)

    def result(outcome, reason):
        return ValidationResult(
            outcome=outcome, reason=reason, required=required_text, provided=provided_text
        )

    expected, comparator = requirement.value, requirement.comparator
    if (
        requirement.kind is not RequirementKind.NUMERIC
        or requirement.unresolved_options
        or expected is None
        or comparator is None
    ):
        return result("insufficient_data", "The spec does not state a resolved numeric limit.")

    expected = _from_text(expected)
    required_basis, provided_basis = _basis_with_unit(expected), _basis_with_unit(provided)
    if required_basis is None or provided_basis is None:
        return result("insufficient_data", "The unit and extracted AC/DC basis conflict.")
    required_basis = _quote_basis(required_basis, requirement.evidence)
    provided_basis = _quote_basis(provided_basis, provided_evidence)
    if required_basis is None or provided_basis is None:
        return result("insufficient_data", "The quoted measurement or voltage basis conflicts.")
    if project_defaults is not None:
        required_basis = required_basis.model_copy(
            update={
                field: getattr(project_defaults, field)
                for field in (
                    "voltage_v",
                    "frequency_hz",
                    "current_type",
                    "rating_term",
                    "duration_s",
                )
                if getattr(required_basis, field) is None
            }
        )
    if issue := compare_basis(required_basis, provided_basis, quantity_type):
        return result(issue.outcome, issue.reason)
    unstated = _unstated_basis(required_basis, provided_basis, quantity_type)
    note = (
        f" Measurement basis not stated in either document: {', '.join(unstated)}."
        if unstated
        else ""
    )

    if not expected.unit or not provided.unit:
        return result("insufficient_data", "The spec or submittal does not state a unit." + note)
    target, _ = _unit_parts(expected.unit)
    converted = to_unit(provided, target)
    if converted is None:
        return result(
            "not_comparable",
            f"The submitted unit {provided.unit!r} cannot be converted to {expected.unit!r}."
            + note,
        )
    spec_limit = _quoted_limit(expected, requirement.evidence)
    offer_limit = _quoted_limit(provided, provided_evidence)
    if spec_limit is None or offer_limit is None:
        return result("insufficient_data", "The extracted value does not match quoted text." + note)
    if (
        spec_limit == "unclear"
        or offer_limit == "unclear"
        or (spec_limit.startswith("upper") and comparator is not Comparator.MAXIMUM)
        or (spec_limit.startswith("lower") and comparator is not Comparator.MINIMUM)
        or (offer_limit.startswith("upper") and converted.value_max is None)
        or (offer_limit.startswith("lower") and converted.value_min is None)
    ):
        return result(
            "insufficient_data",
            "A quoted limit is unclear or conflicts with the extracted bounds." + note,
        )

    low = expected.value_min if comparator is not Comparator.MAXIMUM else None
    high = expected.value_max if comparator is not Comparator.MINIMUM else None
    if comparator is Comparator.EQUAL:
        if low is None or low != high:
            return result("insufficient_data", "The nominal value is not a single number." + note)
        tolerances = {float(before or after) for before, after in _TOLERANCE.findall(required_text)}
        if tolerances:
            if len(tolerances) != 1 or requirement.tolerance_pct not in (None, *tolerances):
                return result(
                    "insufficient_data", "The stated percentage tolerance is unclear." + note
                )
            tolerance = abs(low) * (tolerances.pop() / 100)
            low, high = low - tolerance, low + tolerance
            if not isfinite(low) or not isfinite(high):
                return result(
                    "insufficient_data", "The tolerance exceeds the numeric range." + note
                )

    offered_low, offered_high = converted.value_min, converted.value_max
    if offer_limit.startswith("upper"):
        offered_low = None
    if offer_limit.startswith("lower"):
        offered_high = None
    source, _ = _unit_parts(provided.unit)
    epsilon = 1e-12 if source != target else 0.0

    def below(left: float, right: float, *, exclude_equal: bool = False) -> bool:
        if isclose(left, right, rel_tol=epsilon):
            return exclude_equal
        return left < right

    limits = (
        f"{low:g} to {high:g}"
        if low is not None and high is not None
        else f"{'more than' if spec_limit == 'lower_open' else 'at least'} {low:g}"
        if low is not None
        else f"{'less than' if spec_limit == 'upper_open' else 'at most'} {high:g}"
    )
    description = f"The submitted value ({provided_evidence.quote})"
    lower_open = spec_limit == "lower_open"
    upper_open = spec_limit == "upper_open"
    if offered_low is not None and offered_high is not None:
        outside = (low is not None and below(offered_low, low, exclude_equal=lower_open)) or (
            high is not None and below(high, offered_high, exclude_equal=upper_open)
        )
        overlaps = (low is None or not below(offered_high, low, exclude_equal=lower_open)) and (
            high is None or not below(high, offered_low, exclude_equal=upper_open)
        )
        if outside and overlaps:
            return result(
                "insufficient_data",
                f"{description} crosses the required limits ({limits} {target})." + note,
            )
    if (
        (
            low is not None
            and offered_high is not None
            and below(offered_high, low, exclude_equal=lower_open or offer_limit == "upper_open")
        )
        or (
            high is not None
            and offered_low is not None
            and below(high, offered_low, exclude_equal=upper_open or offer_limit == "lower_open")
        )
        or (
            low is not None
            and offered_low is not None
            and below(offered_low, low, exclude_equal=lower_open and offer_limit != "lower_open")
        )
        or (
            high is not None
            and offered_high is not None
            and below(high, offered_high, exclude_equal=upper_open and offer_limit != "upper_open")
        )
    ):
        return result(
            "fail", f"{description} falls outside the allowed limits ({limits} {target})." + note
        )
    if (low is not None and offered_low is None) or (high is not None and offered_high is None):
        return result(
            "insufficient_data",
            "The submittal does not state the bounds needed to compare." + note,
        )
    return result("pass", f"{description} meets the limits ({limits} {target})." + note)
