"""Shared building blocks: evidence, confidence and the response envelopes."""

from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

NonEmptyStr = Annotated[str, Field(min_length=1, pattern=r"\S")]
PageNumber = Annotated[int, Field(ge=1)]
Score = Annotated[float, Field(ge=0, le=1)]
ReviewHint = NonEmptyStr


class StrictModel(BaseModel):
    """Reject unknown fields and NaN/infinity, so a typo never passes silently."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class ReviewableModel(StrictModel):
    """A result with a confidence score that can be handed to a human."""

    confidence: Score
    needs_human_review: bool
    review_hint: ReviewHint | None = None

    @model_validator(mode="after")
    def _hint_required(self):
        if self.needs_human_review and self.review_hint is None:
            raise ValueError("needs_human_review requires a review_hint")
        return self


class BBox(StrictModel):
    """Box in PDF points, measured from the page's top-left corner."""

    x0: float
    y0: float
    x1: float
    y1: float

    @model_validator(mode="after")
    def _ordered(self):
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError("bbox needs x0 <= x1 and y0 <= y1")
        return self


class TableRef(StrictModel):
    """Table cell location. Row and column indexes start at 0."""

    table_id: NonEmptyStr
    row: int | None = Field(default=None, ge=0)
    col: int | None = Field(default=None, ge=0)
    sheet: str | None = None
    column_headers: list[str] = Field(default_factory=list)
    pages: list[PageNumber] = Field(default_factory=list)


class ParagraphRef(StrictModel):
    """Paragraph location. The index starts at 0 and counts within the whole document."""

    section_number: str | None = Field(default=None, description="None if unnumbered")
    paragraph_index: int = Field(ge=0)


class PageRef(StrictModel):
    """A searched page. `page` is None when a whole document without pages was searched."""

    document_id: NonEmptyStr
    page: PageNumber | None = None


class Evidence(StrictModel):
    """A verbatim quote with at least one locator. Pages start at 1."""

    document_id: NonEmptyStr
    page: PageNumber | None = None
    paragraph_ref: ParagraphRef | None = None
    bbox: BBox | None = None
    section_path: str | None = None
    table_ref: TableRef | None = None
    quote: NonEmptyStr
    verified: bool = False
    used_ocr: bool = False

    @model_validator(mode="after")
    def _has_locator(self):
        if self.page is None and self.table_ref is None and self.paragraph_ref is None:
            raise ValueError("evidence needs a page, table_ref or paragraph_ref")
        return self


class ConfidenceSignal(StrictModel):
    name: NonEmptyStr
    value: Score
    weight: float = Field(ge=0)
    reason: NonEmptyStr


class Confidence(StrictModel):
    """Score built from evidence signals, never from the model rating itself."""

    score: Score
    signals: list[ConfidenceSignal] = Field(min_length=1)


class Money(StrictModel):
    amount: Decimal
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class ResultRef(StrictModel):
    """Points to a saved result that is not a finding."""

    target_type: Literal["requirement", "bid", "scope_item", "award", "risk"]
    target_id: NonEmptyStr


class ActionItem(StrictModel):
    """One line of the 'what to do now' summary. The results it points to hold the evidence."""

    priority: int = Field(ge=1)
    action: NonEmptyStr
    reason: NonEmptyStr
    finding_ids: list[NonEmptyStr] = Field(default_factory=list)
    result_refs: list[ResultRef] = Field(default_factory=list)

    @model_validator(mode="after")
    def _points_to_a_result(self):
        if not self.finding_ids and not self.result_refs:
            raise ValueError("an action must reference a finding or another result")
        return self


class RunStats(StrictModel):
    """Cost and speed. `cost_usd` is None when the provider's price is unknown."""

    models: list[str] = Field(default_factory=list)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cost_usd: float | None = Field(default=None, ge=0)
    latency_seconds: float = Field(ge=0)


class RunResult(StrictModel):
    """Fields shared by every specialist's result."""

    run_id: NonEmptyStr
    trace_id: NonEmptyStr
    actions: list[ActionItem] = Field(default_factory=list)
    stats: RunStats


class ErrorCode(str, Enum):  # noqa: UP042 - matches ARCHITECTURE.md section 7
    UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"
    PARSE_FAILED = "PARSE_FAILED"
    PAGE_UNREADABLE = "PAGE_UNREADABLE"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    INVALID_INPUT = "INVALID_INPUT"
    RESOURCE_NOT_FOUND = "RESOURCE_NOT_FOUND"
    LLM_UNAVAILABLE = "LLM_UNAVAILABLE"
    TIMEOUT = "TIMEOUT"
    TABLE_EXTRACTION_CONFLICT = "TABLE_EXTRACTION_CONFLICT"


RETRYABLE_CODES = frozenset({ErrorCode.LLM_UNAVAILABLE, ErrorCode.TIMEOUT})


class Warning(StrictModel):  # noqa: A001 - name fixed by ARCHITECTURE.md
    """A partial problem; the request still succeeded."""

    code: ErrorCode
    message: NonEmptyStr
    document_id: str | None = None
    page: PageNumber | None = None
    affected_requirement_ids: list[str] = Field(default_factory=list)
    details: dict[str, str] = Field(default_factory=dict)


class ErrorDetail(StrictModel):
    code: ErrorCode
    message: NonEmptyStr
    retryable: bool = False
    details: dict[str, str] = Field(default_factory=dict)
    trace_id: NonEmptyStr

    @model_validator(mode="after")
    def _retryable_matches_code(self):
        self.retryable = self.code in RETRYABLE_CODES
        return self


T = TypeVar("T")


class Success(StrictModel, Generic[T]):
    success: Literal[True] = True
    data: T
    warnings: list[Warning] = Field(default_factory=list)


class Failure(StrictModel):
    success: Literal[False] = False
    error: ErrorDetail
