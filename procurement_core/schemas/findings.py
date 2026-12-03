"""Compliance findings and human review decisions."""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from .common import (
    Evidence,
    NonEmptyStr,
    PageRef,
    ReviewableModel,
    ReviewHint,
    RunResult,
    StrictModel,
)
from .requirements import RequirementKind, StatedValue

__all__ = [
    "ComplianceFinding",
    "ComplianceReport",
    "ConceptMatch",
    "FindingEvidence",
    "FindingStatus",
    "ProposedValue",
    "ReviewDecision",
    "ReviewHint",
    "ValidationOutcome",
    "ValidationResult",
]


class ValidationOutcome(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    NOT_COMPARABLE = "not_comparable"
    INSUFFICIENT_DATA = "insufficient_data"


class ValidationResult(StrictModel):
    """A validator's decision. The LLM never creates one."""

    outcome: ValidationOutcome
    reason: NonEmptyStr
    required: str | None = None
    provided: str | None = None


class FindingStatus(StrEnum):
    COMPLIES = "complies"
    DEVIATES = "deviates"
    MISSING = "missing"
    NOT_COMPARABLE = "not_comparable"
    INSUFFICIENT_DATA = "insufficient_data"


OUTCOME_STATUS = {
    ValidationOutcome.PASS: FindingStatus.COMPLIES,
    ValidationOutcome.FAIL: FindingStatus.DEVIATES,
    ValidationOutcome.NOT_COMPARABLE: FindingStatus.NOT_COMPARABLE,
    ValidationOutcome.INSUFFICIENT_DATA: FindingStatus.INSUFFICIENT_DATA,
}


class ProposedValue(StrictModel):
    """What the LLM read in a submittal. It holds no verdict."""

    value: StatedValue
    feature_stated: bool | None = Field(
        default=None, description="True if stated present, False if stated absent"
    )
    evidence: Evidence


LLM_DECIDABLE_KINDS = frozenset(
    {RequirementKind.FEATURE, RequirementKind.DOCUMENT, RequirementKind.QUALITATIVE}
)


class ConceptMatch(StrictModel):
    """A curated `equivalent` entry from concepts.yaml. Related terms never count."""

    required_term: NonEmptyStr
    found_term: NonEmptyStr
    relation: Literal["equivalent"] = "equivalent"
    source: NonEmptyStr


class ComplianceFinding(ReviewableModel):
    """`decided_by` is "validator" for any decision made by code, including missing."""

    finding_id: NonEmptyStr
    requirement_id: NonEmptyStr
    requirement_kind: RequirementKind
    submittal_document_ids: list[NonEmptyStr] = Field(min_length=1)
    status: FindingStatus
    decided_by: Literal["validator", "llm_verified_quote"]
    spec_evidence: Evidence
    submittal_evidence: list[Evidence] = Field(default_factory=list)
    pages_searched: list[PageRef] = Field(default_factory=list)
    validation: ValidationResult | None = None
    concept_match: ConceptMatch | None = None

    @model_validator(mode="after")
    def _status_is_supported(self):
        allowed = set(self.submittal_document_ids)
        cited = {e.document_id for e in self.submittal_evidence}
        searched = {p.document_id for p in self.pages_searched}
        if not cited | searched <= allowed:
            raise ValueError("evidence and pages_searched must be in submittal_document_ids")
        if not all(e.verified for e in [self.spec_evidence, *self.submittal_evidence]):
            raise ValueError("unverified quotes must be dropped, not reported")

        if self.validation and OUTCOME_STATUS[self.validation.outcome] is not self.status:
            raise ValueError("status must match the validator's outcome")
        decided = {
            FindingStatus.COMPLIES,
            FindingStatus.DEVIATES,
            FindingStatus.NOT_COMPARABLE,
        }
        by_llm = self.decided_by == "llm_verified_quote"
        if by_llm:
            if self.requirement_kind not in LLM_DECIDABLE_KINDS:
                raise ValueError(
                    f"only a validator may decide a {self.requirement_kind} requirement"
                )
            if self.validation:
                raise ValueError("an LLM-decided finding cannot carry a validator result")
            if not self.submittal_evidence:
                raise ValueError("an LLM-decided finding needs a submittal quote")
            confirmed = self.concept_match and self.status is FindingStatus.COMPLIES
            if not self.needs_human_review and not confirmed:
                raise ValueError("an LLM-decided finding needs human review")
        elif self.concept_match:
            raise ValueError("concept_match is only for LLM-decided findings")
        elif self.status in decided and not (self.validation and self.submittal_evidence):
            raise ValueError(f"{self.status} needs a validator result and submittal evidence")
        if self.status is FindingStatus.MISSING and (
            self.submittal_evidence or not self.pages_searched
        ):
            raise ValueError("missing needs pages_searched and no submittal evidence")
        return self


class ComplianceReport(RunResult):
    spec_document_id: NonEmptyStr
    submittal_document_ids: list[NonEmptyStr] = Field(min_length=1)
    findings: list[ComplianceFinding]

    @model_validator(mode="after")
    def _actions_point_to_findings(self):
        known = {f.finding_id for f in self.findings}
        if any(not set(a.finding_ids) <= known for a in self.actions):
            raise ValueError("an action references an unknown finding")
        return self


class FindingEvidence(StrictModel):
    """Response only; `is_current` is computed by the repository and never stored."""

    finding: ComplianceFinding
    is_current: bool = Field(description="False once a cited document is superseded")


class ReviewDecision(StrictModel):
    run_id: NonEmptyStr
    target_type: Literal["requirement", "finding", "bid", "award", "risk"]
    target_id: NonEmptyStr
    decision: Literal["approve", "override", "reject"]
    override_status: FindingStatus | None = None
    reviewer: NonEmptyStr
    note: str | None = None
    decided_at: datetime

    @model_validator(mode="after")
    def _override_has_reason(self):
        if self.decision == "override" and not self.note:
            raise ValueError("an override needs a note")
        if self.override_status and (self.decision != "override" or self.target_type != "finding"):
            raise ValueError("override_status is only for overriding a finding")
        return self
