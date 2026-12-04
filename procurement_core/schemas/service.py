"""Request and combined-result shapes for the application service."""

from datetime import date
from typing import Literal

from pydantic import Field

from .bids import LeveledComparison, ScopeItem, UserPrice
from .common import Evidence, NonEmptyStr, RunResult, StrictModel
from .findings import ComplianceReport
from .requirements import RequirementSet
from .risk import Assumption, RiskReport


class VendorSubmittals(StrictModel):
    vendor_id: NonEmptyStr
    document_ids: list[NonEmptyStr] = Field(min_length=1)


class LevelBidsRequest(StrictModel):
    project_id: NonEmptyStr
    bid_document_ids: list[NonEmptyStr] = Field(min_length=1)
    spec_document_id: str | None = None
    scope: list[ScopeItem] = Field(default_factory=list)
    user_prices: list[UserPrice] = Field(default_factory=list)
    # Commercial terms the buyer requires. Each check runs only when its value is given.
    need_by_date: date | None = None  # the bid price must hold through this date
    required_freight_terms: NonEmptyStr | None = None
    required_payment_terms: NonEmptyStr | None = None
    order_date: date | None = None  # places lead times counted from order on the calendar
    approval_date: date | None = None  # places lead times counted from approval on the calendar


class ReviewPackageRequest(StrictModel):
    project_id: NonEmptyStr
    spec_document_id: NonEmptyStr
    bid_document_ids: list[NonEmptyStr] = Field(min_length=1)
    submittals: list[VendorSubmittals] = Field(min_length=1)
    scope: list[ScopeItem] = Field(default_factory=list)
    user_prices: list[UserPrice] = Field(default_factory=list)
    order_date: date | None = None
    need_by: date | None = None
    assumptions: list[Assumption] = Field(default_factory=list)


class PendingReview(StrictModel):
    target_type: Literal["requirement", "finding", "bid", "award", "risk"]
    target_id: NonEmptyStr
    review_hint: NonEmptyStr


class DraftEmail(StrictModel):
    """A draft only. Nothing in Switchyard sends email."""

    vendor_id: NonEmptyStr
    subject: NonEmptyStr
    body: NonEmptyStr
    evidence: list[Evidence] = Field(min_length=1)
    status: Literal["draft"] = "draft"


class PackageReview(RunResult):
    status: Literal["pending_review", "complete"]
    requirements: RequirementSet
    comparison: LeveledComparison
    compliance: list[ComplianceReport] = Field(default_factory=list)
    risk: RiskReport | None = None
    pending_reviews: list[PendingReview] = Field(default_factory=list)
    draft_emails: list[DraftEmail] = Field(default_factory=list)


class GeneratedFile(StrictModel):
    """A file written by the service, such as a report or highlighted page."""

    path: NonEmptyStr
    filename: NonEmptyStr
    media_type: NonEmptyStr
