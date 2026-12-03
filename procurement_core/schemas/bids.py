"""Bids, leveling and award recommendation."""

from datetime import date
from enum import StrEnum

from pydantic import Field, model_validator

from .common import Evidence, Money, NonEmptyStr, ReviewableModel, RunResult, StrictModel


class CitedItem(StrictModel):
    """Anything read from a bid carries at least one quote."""

    evidence: list[Evidence] = Field(min_length=1)


class ScopeItem(StrictModel):
    """One line of the common scope every bid is compared on."""

    scope_item_id: NonEmptyStr
    description: NonEmptyStr
    requirement_ids: list[str] = Field(default_factory=list)


class PricedItem(CitedItem):
    description: NonEmptyStr
    price: Money | None = None
    scope_item_id: str | None = None


class Exclusion(CitedItem):
    description: NonEmptyStr
    scope_item_id: str | None = None


class Condition(CitedItem):
    description: NonEmptyStr


class Alternate(PricedItem):
    """Separately priced option; never part of the base price."""


class Allowance(PricedItem):
    """Placeholder amount included in the bid."""


class PriceValidity(CitedItem):
    """A stated end date, or a number of days."""

    valid_until: date | None = None
    valid_days: int | None = Field(default=None, gt=0)


class CitedTerm(CitedItem):
    text: NonEmptyStr


class ClockStart(StrEnum):
    ARO = "after_receipt_of_order"
    APPROVED_SUBMITTALS = "after_approved_submittals"
    OTHER = "other"
    NOT_STATED = "not_stated"


class LeadTime(CitedItem):
    min_weeks: float = Field(ge=0)
    max_weeks: float = Field(ge=0)
    clock_start: ClockStart

    @model_validator(mode="after")
    def _ordered(self):
        if self.min_weeks > self.max_weeks:
            raise ValueError("min_weeks must not exceed max_weeks")
        return self


class Bid(ReviewableModel):
    bid_id: NonEmptyStr
    vendor_id: NonEmptyStr
    vendor_name: NonEmptyStr
    document_ids: list[NonEmptyStr] = Field(min_length=1)
    base_price: PricedItem | None = None
    items: list[PricedItem] = Field(default_factory=list)
    exclusions: list[Exclusion] = Field(default_factory=list)
    conditions: list[Condition] = Field(default_factory=list)
    alternates: list[Alternate] = Field(default_factory=list)
    allowances: list[Allowance] = Field(default_factory=list)
    price_validity: PriceValidity | None = None
    freight_terms: CitedTerm | None = None
    payment_terms: CitedTerm | None = None
    lead_time: LeadTime | None = None


class UserPrice(StrictModel):
    """A gap price typed in by the user. The system never creates one."""

    scope_item_id: NonEmptyStr
    vendor_id: str | None = Field(default=None, description="None applies to every vendor")
    price: Money
    note: str | None = None


class ScopeStatus(StrEnum):
    INCLUDED = "included"
    PRICED_SEPARATELY = "priced_separately"
    EXCLUDED = "excluded"
    NOT_MENTIONED = "not_mentioned"
    UNCLEAR = "unclear"


class LeveledCell(StrictModel):
    """One vendor on one scope item."""

    scope_item_id: NonEmptyStr
    bid_id: NonEmptyStr
    status: ScopeStatus
    stated_price: Money | None = None
    user_price: UserPrice | None = None
    unpriced_gap: bool
    evidence: list[Evidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def _supported(self):
        if self.status is not ScopeStatus.NOT_MENTIONED and not self.evidence:
            raise ValueError("a scope status read from a bid needs evidence")
        if self.status is ScopeStatus.INCLUDED:
            gap = False
        else:
            gap = self.stated_price is None and self.user_price is None
        if self.unpriced_gap != gap:
            raise ValueError("unpriced_gap must be true when non-included scope has no price")
        return self


class LeveledTotal(StrictModel):
    """`total` is None when it cannot be worked out without inventing a number."""

    bid_id: NonEmptyStr
    total: Money | None = None
    complete: bool = Field(description="True only when no unpriced gaps remain")
    unpriced_scope_item_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _complete_matches(self):
        if self.complete and (self.total is None or self.unpriced_scope_item_ids):
            raise ValueError("a complete total needs an amount and no unpriced gaps")
        return self


class AwardRecommendation(ReviewableModel):
    recommended_bid_id: str | None = None
    reasons: list[NonEmptyStr] = Field(min_length=1)
    evidence: list[Evidence] = Field(default_factory=list)

    @model_validator(mode="after")
    def _abstaining_goes_to_human(self):
        if self.recommended_bid_id is None and not self.needs_human_review:
            raise ValueError("no recommendation requires human review")
        if self.recommended_bid_id is not None and not self.evidence:
            raise ValueError("an award recommendation needs evidence")
        return self


class LeveledComparison(RunResult):
    scope: list[ScopeItem]
    bids: list[Bid] = Field(min_length=1)
    cells: list[LeveledCell]
    totals: list[LeveledTotal]
    recommendation: AwardRecommendation

    @model_validator(mode="after")
    def _known_ids(self):
        bids = {b.bid_id for b in self.bids}
        scope = {s.scope_item_id for s in self.scope}
        used = {c.bid_id for c in self.cells} | {t.bid_id for t in self.totals}
        if self.recommendation.recommended_bid_id:
            used.add(self.recommendation.recommended_bid_id)
        if not used <= bids or not {c.scope_item_id for c in self.cells} <= scope:
            raise ValueError("comparison refers to an unknown bid or scope item")
        return self
