"""Shared validator types. Defined in schemas so every lane uses the same ones."""

from procurement_core.schemas.findings import ValidationOutcome, ValidationResult

__all__ = ["ValidationOutcome", "ValidationResult"]
