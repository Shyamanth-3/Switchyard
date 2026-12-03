"""Dataset packaging; nested business objects use the frozen application schemas."""

from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator

from procurement_core.schemas.bids import LeveledCell, LeveledComparison, ScopeItem
from procurement_core.schemas.common import StrictModel
from procurement_core.schemas.documents import DocumentRecord, ParsedDocument
from procurement_core.schemas.findings import ComplianceFinding, ComplianceReport
from procurement_core.schemas.requirements import Requirement, RequirementSet


class EvalInput(StrictModel):
    case_id: str
    project_id: str = "project-alpha"
    spec_document_id: str
    submittal_document_ids: list[str]
    bid_document_ids: list[str]
    scored_requirement_ids: list[str]
    files: dict[str, str]
    documents: list[DocumentRecord]
    scope: list[ScopeItem]


class Seed(StrictModel):
    issue: str
    target_ids: list[str] = Field(min_length=1)
    expected: str
    description: str
    synthetic: bool = True


class GroundTruth(StrictModel):
    input: EvalInput
    seeds: list[Seed]
    synthetic_requirement_ids: list[str]
    requirements: RequirementSet
    compliance: ComplianceReport
    comparison: LeveledComparison
    citation_reference: dict[str, ParsedDocument]

    @model_validator(mode="after")
    def _references(self):
        known = {r.requirement_id for r in self.requirements.requirements}
        if {f.requirement_id for f in self.compliance.findings} != known:
            raise ValueError("Every scored requirement needs exactly one expected finding")
        if len(self.compliance.findings) != len(known):
            raise ValueError("Duplicate finding target")
        if not set(self.synthetic_requirement_ids) <= known:
            raise ValueError("Unknown synthetic requirement")
        return self


class Prediction(StrictModel):
    requirements: list[Requirement] = Field(default_factory=list)
    findings: list[ComplianceFinding] = Field(default_factory=list)
    cells: list[LeveledCell] = Field(default_factory=list)
    llm_requests: int = Field(default=0, ge=0)


class CaseParameters(StrictModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    issue: str = Field(min_length=1)
    sccr_ka: float = Field(default=100, gt=0)
    sccr_range_ka: tuple[float, float] | None = None
    rating_voltage_v: float | None = Field(default=480, gt=0)
    duration_s: float = Field(default=0.5, gt=0)
    omit_remote_racking: bool = False
    omit_design_tests: bool = False
    breaker_unit: Literal["kA", "kAIC", "A"] = "kA"
    breaker_ka: float = Field(default=100, gt=0)
    split_table: bool = False
    bid_scope: Literal["included", "excluded", "not_mentioned", "priced_separately"] = "included"

    @model_validator(mode="after")
    def _range(self):
        if self.sccr_range_ka and not 0 < self.sccr_range_ka[0] <= self.sccr_range_ka[1]:
            raise ValueError("SCCR range needs positive ordered endpoints")
        return self


class VendorPrices(StrictModel):
    a: Decimal = Field(ge=0)
    b: Decimal = Field(ge=0)


class GeneratorParameters(StrictModel):
    base_price_usd: VendorPrices
    alternate_price_usd: Decimal = Field(ge=0)
    cases: list[CaseParameters] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self):
        ids = [case.id for case in self.cases]
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate case IDs")
        return self
