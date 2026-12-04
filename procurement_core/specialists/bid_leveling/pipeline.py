"""Bid leveling end to end: extract, check, level, recommend.

Callable on its own. Commercial pass or fail comes only from validators; the user supplies
every requirement they check against. Nothing is inferred.
"""

import time
import uuid
from datetime import date

from procurement_core.llm.client import LLMClient
from procurement_core.observability.tracing import new_trace_id
from procurement_core.schemas.bids import (
    Bid,
    ClockStart,
    LeveledCell,
    LeveledComparison,
    ScopeItem,
    ScopeStatus,
    UserPrice,
)
from procurement_core.schemas.common import (
    ActionItem,
    ErrorCode,
    ErrorDetail,
    Failure,
    ResultRef,
    RunStats,
    StrictModel,
    Warning,
)
from procurement_core.schemas.documents import DocumentRecord, DocumentType, ParsedDocument
from procurement_core.schemas.requirements import Requirement
from procurement_core.validators.commercial import validate_price_validity, validate_term
from procurement_core.validators.schedule import arrival_window

from .extract import Extraction, extract_bids, group_by_vendor
from .level import derive_scope, level
from .recommend import recommend

CLOCK = {
    ClockStart.ARO: "after receipt of order",
    ClockStart.APPROVED_SUBMITTALS: "after approved submittals",
    ClockStart.OTHER: "from another milestone",
    ClockStart.NOT_STATED: "with no stated start",
}


class CommercialTerms(StrictModel):
    """What the buyer requires. Each check runs only when its value is given."""

    needed_on: date | None = None  # price must hold through this date
    freight_terms: str | None = None
    payment_terms: str | None = None
    order_date: date | None = None  # places ARO lead times on the calendar
    submittal_approval: date | None = None  # places after-approval lead times on the calendar


def level_bids(
    bid_documents: list[tuple[DocumentRecord, ParsedDocument]],
    llm: LLMClient,
    *,
    scope: list[ScopeItem] = (),
    requirements: list[Requirement] = (),
    user_prices: list[UserPrice] = (),
    terms: CommercialTerms | None = None,
) -> tuple[LeveledComparison, list[Warning]] | Failure:
    """Compare bids on the user's checklist plus the spec's feature and document requirements."""
    started = time.monotonic()
    run_id, trace_id = uuid.uuid4().hex, new_trace_id()
    terms = terms or CommercialTerms()
    scope = derive_scope(list(scope), list(requirements))
    if problem := _bad_input(bid_documents, scope, user_prices):
        return _fail(ErrorCode.INVALID_INPUT, problem, trace_id)

    extraction = extract_bids(
        group_by_vendor(bid_documents), scope, llm, trace_id=trace_id, run_id=run_id
    )
    if isinstance(extraction, Failure):
        return extraction
    bids, concerns, notes = _check(extraction, terms)
    cells, totals = level(bids, scope, list(user_prices), extraction.unclear)
    if extraction.unread:
        concerns.append("bids not read: " + ", ".join(extraction.unread))
    recommendation = recommend(bids, cells, totals, concerns, notes)
    warnings = extraction.warnings + [
        Warning(
            code=ErrorCode.PAGE_UNREADABLE,
            message=f"Page {p.page} of {r.filename} could not be read",
            document_id=r.document_id,
            page=p.page,
        )
        for r, parsed in bid_documents
        for p in parsed.pages
        if not p.readable
    ]
    comparison = LeveledComparison(
        run_id=run_id,
        trace_id=trace_id,
        actions=_actions(bids, cells, recommendation, run_id),
        stats=_total(extraction.stats, time.monotonic() - started),
        scope=scope,
        bids=bids,
        cells=cells,
        totals=totals,
        recommendation=recommendation,
    )
    return comparison, warnings


def _bad_input(documents, scope: list[ScopeItem], user_prices) -> str | None:
    if not documents:
        return "no bid documents given"
    if wrong := [r.document_id for r, _ in documents if r.document_type is not DocumentType.BID]:
        return f"not bid documents: {', '.join(wrong)}"
    ids = [s.scope_item_id for s in scope]
    if len(ids) != len(set(ids)):
        return "scope item IDs must be unique"
    if unknown := {p.scope_item_id for p in user_prices} - set(ids):
        return f"user prices for unknown scope items: {', '.join(sorted(unknown))}"
    return None


def _check(
    extraction: Extraction, terms: CommercialTerms
) -> tuple[list[Bid], list[str], list[str]]:
    """Run the commercial validators. Returns bids with review set, concerns and notes."""
    bids, concerns, notes = [], [], []
    for bid in extraction.bids:
        results = []
        if terms.needed_on:
            results.append(
                (
                    "price validity",
                    validate_price_validity(
                        bid.price_validity, extraction.bid_dates.get(bid.bid_id), terms.needed_on
                    ),
                )
            )
        if terms.freight_terms:
            results.append(("freight terms", validate_term(terms.freight_terms, bid.freight_terms)))
        if terms.payment_terms:
            results.append(("payment terms", validate_term(terms.payment_terms, bid.payment_terms)))
        failed = [f"{name}: {r.outcome} ({r.reason})" for name, r in results if r.outcome != "pass"]
        notes += [
            f"{bid.vendor_name} {name}: {r.reason}" for name, r in results if r.outcome == "pass"
        ]
        if failed:
            concerns += [f"{bid.vendor_name} {f}" for f in failed]
            hint = "; ".join(filter(None, [bid.review_hint, *failed]))
            bid = bid.model_copy(update={"needs_human_review": True, "review_hint": hint})
        if lt := bid.lead_time:
            window = arrival_window(lt, terms.order_date, terms.submittal_approval)
            when = f", arriving {window[0]} to {window[1]}" if window else ""
            notes.append(
                f"{bid.vendor_name} lead time: {lt.min_weeks:g}-{lt.max_weeks:g} weeks "
                f"{CLOCK[lt.clock_start]}{when}."
            )
        bids.append(bid)
    clocks = {b.lead_time.clock_start for b in bids if b.lead_time}
    dated = terms.order_date and terms.submittal_approval
    if len(clocks) > 1 and not dated:
        concerns.append(
            "lead times start from different milestones; give the order and submittal approval "
            "dates to compare them"
        )
    return bids, concerns, notes


def _actions(bids: list[Bid], cells: list[LeveledCell], recommendation, run_id) -> list[ActionItem]:
    actions = []
    for bid in bids:
        row = [c for c in cells if c.bid_id == bid.bid_id]
        gaps = [
            c.scope_item_id for c in row if c.unpriced_gap and c.status is not ScopeStatus.UNCLEAR
        ]
        unclear = [c.scope_item_id for c in row if c.status is ScopeStatus.UNCLEAR]
        refs = [ResultRef(target_type="bid", target_id=bid.bid_id)]
        if gaps:
            actions.append(
                ActionItem(
                    priority=1,
                    action=f"Ask {bid.vendor_name} to price {', '.join(gaps)}, or enter a price",
                    reason="Excluded or unmentioned scope has no price; totals are not comparable",
                    result_refs=refs
                    + [ResultRef(target_type="scope_item", target_id=g) for g in gaps],
                )
            )
        if unclear:
            actions.append(
                ActionItem(
                    priority=1,
                    action=f"Ask {bid.vendor_name} whether {', '.join(unclear)} is included",
                    reason="The bid's wording on this scope is unclear or contradictory",
                    result_refs=refs
                    + [ResultRef(target_type="scope_item", target_id=u) for u in unclear],
                )
            )
        if bid.needs_human_review:
            actions.append(
                ActionItem(
                    priority=2,
                    action=f"Check {bid.vendor_name}'s bid",
                    reason=bid.review_hint or "review needed",
                    result_refs=refs,
                )
            )
    if recommendation.needs_human_review:
        actions.append(
            ActionItem(
                priority=1,
                action="Review the award recommendation before acting on it",
                reason=recommendation.review_hint or "review needed",
                result_refs=[ResultRef(target_type="award", target_id=run_id)],
            )
        )
    return sorted(actions, key=lambda a: a.priority)


def _total(stats: list[RunStats], latency: float) -> RunStats:
    costs = [s.cost_usd for s in stats]
    return RunStats(
        models=list(dict.fromkeys(m for s in stats for m in s.models)),
        input_tokens=sum(s.input_tokens for s in stats),
        output_tokens=sum(s.output_tokens for s in stats),
        cost_usd=None if None in costs else sum(costs),
        latency_seconds=latency,
    )


def _fail(code: ErrorCode, message: str, trace_id: str) -> Failure:
    return Failure(error=ErrorDetail(code=code, message=message, trace_id=trace_id))
