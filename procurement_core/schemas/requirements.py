"""Requirements, and the value shape shared with submittals."""

from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from .common import Evidence, NonEmptyStr, ReviewableModel, RunResult, StrictModel


class RequirementKind(StrEnum):
    NUMERIC = "numeric"
    STANDARD = "standard"
    FEATURE = "feature"
    DOCUMENT = "document"
    COMMERCIAL = "commercial"
    QUALITATIVE = "qualitative"


class Comparator(StrEnum):
    EQUAL = "equal"
    MINIMUM = "minimum"
    MAXIMUM = "maximum"
    RANGE = "range"


class MeasurementBasis(StrictModel):
    """Conditions a value was measured under. None means the document does not say."""

    voltage_v: float | None = Field(default=None, gt=0)
    duration_s: float | None = Field(default=None, gt=0)
    current_type: Literal["ac", "dc"] | None = None
    frequency_hz: float | None = Field(default=None, gt=0)
    test_standard: str | None = None
    rating_term: str | None = Field(
        default=None, description="Rating as named, e.g. short-time withstand or SCCR"
    )
    other: str | None = None


class StatedValue(StrictModel):
    """A value as a document states it. A single number sets both bounds equal."""

    value_text: str | None = Field(default=None, description="Verbatim, e.g. '65,000 A'")
    value_min: float | None = None
    value_max: float | None = None
    unit: str | None = None
    basis: MeasurementBasis = Field(default_factory=MeasurementBasis)
    standards: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _bounds_ordered(self):
        if (
            self.value_min is not None
            and self.value_max is not None
            and self.value_min > self.value_max
        ):
            raise ValueError("value_min must not exceed value_max")
        return self


class InheritedBasis(StrictModel):
    """A basis value taken from another item in the same parent paragraph, with its source."""

    field: Literal["voltage_v", "frequency_hz", "duration_s"]
    evidence: Evidence


class Requirement(ReviewableModel):
    """One atomic requirement. The ID uses the spec paragraph when there is one."""

    requirement_id: NonEmptyStr = Field(examples=["2.2.3-a"])
    spec_document_id: NonEmptyStr
    paragraph: str | None = Field(default=None, examples=["2.2.3"])
    kind: RequirementKind
    subject: NonEmptyStr = Field(description="What is being required, e.g. main bus rating")
    text: NonEmptyStr
    value: StatedValue | None = None
    comparator: Comparator | None = None
    tolerance_pct: float | None = Field(default=None, ge=0)
    or_equal_allowed: bool = False
    condition: str | None = Field(default=None, description="When it applies, if not always")
    unresolved_options: list[str] = Field(
        default_factory=list,
        description="Bracketed spec choices nobody has selected; needs a human",
    )
    evidence: Evidence
    inherited_basis: list[InheritedBasis] = Field(default_factory=list)

    @model_validator(mode="after")
    def _consistent(self):
        if self.evidence.document_id != self.spec_document_id:
            raise ValueError("evidence must come from the spec document")
        if self.paragraph and not self.requirement_id.startswith(self.paragraph):
            raise ValueError("requirement_id must start with the paragraph number")
        if self.kind is RequirementKind.NUMERIC and not self.unresolved_options:
            v = self.value
            low = v is not None and v.value_min is not None
            high = v is not None and v.value_max is not None
            ok = {
                Comparator.MINIMUM: low,
                Comparator.MAXIMUM: high,
                Comparator.EQUAL: low and high,
                Comparator.RANGE: low and high,
            }
            if self.comparator is None or not ok[self.comparator]:
                raise ValueError("a numeric requirement needs a comparator and its bounds")
        return self


class RequirementSet(RunResult):
    spec_document_id: NonEmptyStr
    requirements: list[Requirement]

    @model_validator(mode="after")
    def _unique_ids(self):
        ids = [r.requirement_id for r in self.requirements]
        if len(ids) != len(set(ids)):
            raise ValueError("requirement_id must be unique within a spec")
        if any(r.spec_document_id != self.spec_document_id for r in self.requirements):
            raise ValueError("every requirement must belong to this spec")
        return self
