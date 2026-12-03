"""Delivery risk (conditional)."""

from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from .bids import LeadTime
from .common import Evidence, NonEmptyStr, ReviewableModel, RunResult, StrictModel


class Assumption(StrictModel):
    """A number used in the forecast. Outputs must show a user assumption as one."""

    name: NonEmptyStr
    value: float
    unit: NonEmptyStr
    source: Literal["user_assumption", "document"]
    evidence: Evidence | None = None

    @model_validator(mode="after")
    def _cited(self):
        if self.source == "document" and self.evidence is None:
            raise ValueError("a document assumption needs evidence")
        if self.source == "user_assumption" and self.evidence is not None:
            raise ValueError("a user assumption must not look cited")
        return self


class RiskInput(StrictModel):
    item_id: NonEmptyStr
    description: NonEmptyStr
    order_date: date | None = None
    need_by: date
    need_by_evidence: Evidence | None = Field(
        default=None, description="None when the user typed the date"
    )
    lead_time: LeadTime
    expected_submittal_approval: date | None = None
    finding_ids: list[str] = Field(default_factory=list)
    resubmittal_cycles: int = Field(default=0, ge=0)
    assumptions: list[Assumption] = Field(default_factory=list)


class ArrivalForecast(StrictModel):
    p50: date
    p90: date

    @model_validator(mode="after")
    def _ordered(self):
        if self.p50 > self.p90:
            raise ValueError("p50 must not be after p90")
        return self


class RiskItem(ReviewableModel):
    item_id: NonEmptyStr
    rank: int = Field(ge=1)
    forecast: ArrivalForecast | None = Field(
        default=None, description="None when inputs are not enough to forecast"
    )
    need_by: date
    float_days_p50: int | None = None
    float_days_p90: int | None = None
    suggested_action: NonEmptyStr
    assumptions: list[Assumption] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def _has_source(self):
        if not self.evidence and not self.assumptions:
            raise ValueError("a risk needs evidence or a labeled assumption")
        return self

    @model_validator(mode="after")
    def _float_matches(self):
        expected = (None, None)
        if self.forecast:
            expected = (
                (self.need_by - self.forecast.p50).days,
                (self.need_by - self.forecast.p90).days,
            )
        elif not self.needs_human_review:
            raise ValueError("no forecast requires human review")
        if (self.float_days_p50, self.float_days_p90) != expected:
            raise ValueError("float days must equal need_by minus the forecast date")
        return self


class RiskReport(RunResult):
    items: list[RiskItem]
