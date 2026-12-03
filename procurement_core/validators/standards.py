"""Specialists call validate_standard. The internal registry stores direct sourced matches."""

from pathlib import Path

import yaml

from procurement_core.schemas.requirements import Requirement, RequirementKind, StatedValue
from procurement_core.validators.base import ValidationResult

_REGISTRY = Path(__file__).with_name("standards.yaml")


def _key(reference: str) -> str:
    return " ".join(reference.upper().split())


def _load_standards(path: Path) -> dict[tuple[str, str], str]:
    """Load entries with exactly three string fields: required, provided, source."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("standards"), list):
        raise ValueError("Expected a standards list.")
    matches = {}
    for entry in data["standards"]:
        fields = ("required", "provided", "source")
        if (
            not isinstance(entry, dict)
            or set(entry) != set(fields)
            or any(not isinstance(entry[f], str) or not entry[f].strip() for f in fields)
        ):
            raise ValueError("Each standard match needs required, provided and source strings.")
        pair = (_key(entry["required"]), _key(entry["provided"]))
        if pair in matches:
            raise ValueError("Duplicate standard match.")
        matches[pair] = entry["source"].strip()
    return matches


def validate_standard(requirement: Requirement, provided: StatedValue) -> ValidationResult:
    """Require an exact or directly curated match for each required reference."""
    required = requirement.value.standards if requirement.value else []
    offered = [ref for ref in provided.standards if ref.strip()]

    def result(outcome, reason):
        return ValidationResult(
            outcome=outcome,
            reason=reason,
            required=", ".join(required) or None,
            provided=", ".join(offered) or None,
        )

    if (
        requirement.kind is not RequirementKind.STANDARD
        or requirement.unresolved_options
        or not required
        or not all(ref.strip() for ref in required)
        or not offered
    ):
        return result("insufficient_data", "Resolved standard references are needed on both sides.")

    offered_keys = {_key(ref) for ref in offered}
    unmatched = [ref for ref in required if _key(ref) not in offered_keys]
    if not unmatched:
        return result("pass", "The submittal states the exact required standard references.")
    try:
        curated = _load_standards(_REGISTRY)
    except (OSError, ValueError, yaml.YAMLError):
        return result("insufficient_data", "The curated standards registry could not be read.")

    sources = []
    for reference in unmatched:
        source = next(
            (
                curated[(_key(reference), _key(candidate))]
                for candidate in offered
                if (_key(reference), _key(candidate)) in curated
            ),
            None,
        )
        if source is None:
            return result("insufficient_data", f"No exact or curated match for {reference}.")
        sources.append(f"{reference} ({source})")
    return result("pass", f"Curated standard matches confirmed by {', '.join(sources)}.")
