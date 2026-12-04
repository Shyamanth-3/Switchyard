from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from procurement_core.llm.client import BatchItem, BatchOutput, BatchResult, LLMResponse
from procurement_core.schemas.bids import ClockStart, ScopeItem, ScopeStatus, UserPrice
from procurement_core.schemas.common import ErrorCode, ErrorDetail, Failure, Money, RunStats
from procurement_core.schemas.documents import DocumentRecord, DocumentType, ParsedDocument
from procurement_core.schemas.requirements import Requirement
from procurement_core.schemas.service import LevelBidsRequest
from procurement_core.specialists.bid_leveling.extract import EMPTY, XBid, XExclusion, XPriced
from procurement_core.specialists.bid_leveling.level import derive_scope
from procurement_core.specialists.bid_leveling.pipeline import level_bids

STATS = RunStats(models=["m"], input_tokens=1, output_tokens=1, cost_usd=0.01, latency_seconds=1)
SCOPE = [
    ScopeItem(scope_item_id="gear", description="Switchgear assembly"),
    ScopeItem(scope_item_id="racking", description="Remote racking mechanism"),
]


class FakeLLM:
    def __init__(self, answers, fail=()):
        self.answers, self.fail, self.calls = answers, fail, 0

    def complete_batches(self, *, items, **_):
        self.items = items
        out = []
        for bid_id in items:
            if bid_id in self.fail:
                error = ErrorDetail(code=ErrorCode.LLM_UNAVAILABLE, message="down", trace_id="t")
                out.append(BatchResult([bid_id], Failure(error=error)))
                continue
            value = BatchOutput[XBid](
                items=[BatchItem[XBid](id=bid_id, results=[self.answers[bid_id]])]
            )
            out.append(BatchResult([bid_id], LLMResponse(value, STATS, 1, False)))
        return out


def record(vendor, doc_id=None):
    return DocumentRecord(
        document_id=doc_id or f"bid-{vendor}",
        project_id="p",
        vendor_id=vendor,
        document_type=DocumentType.BID,
        sha256="a" * 64,
        filename=f"{vendor}.pdf",
        page_count=1,
        parser_version="1",
        ingested_at=datetime.now(UTC),
    )


def pdf(text):
    return ParsedDocument.model_validate(
        {
            "sha256": "a" * 64,
            "parser_version": "1",
            "parser_config_hash": "c",
            "pages": [{"page": 1, "normalized_text": text}],
        }
    )


def xlsx(lines):
    return ParsedDocument.model_validate(
        {
            "sha256": "a" * 64,
            "parser_version": "1",
            "parser_config_hash": "c",
            "tables": [
                {
                    "table_id": "t0",
                    "sheet": "Bid",
                    "cells": [{"row": r, "col": 0, "text": t} for r, t in enumerate(lines)],
                }
            ],
        }
    )


A_TEXT = (
    "Vendor A Electric\nBase price: USD 100000\nSwitchgear assembly: included\n"
    "Remote racking mechanism: see footnote 1\n"
    "Footnote 1: Remote racking mechanism excluded from base price.\n"
    "Lead time: 30 weeks ARO\nFreight: FOB factory, freight allowed"
)
B_LINES = [
    "Vendor B Electric",
    "Base price: USD 95000",
    "Switchgear assembly: included",
    "Alternate 1: Remote racking mechanism separately priced: USD 5000",
    "Lead time: 40 weeks after approval of submittals",
]


def _bid(kw, **fields):
    return XBid.model_validate(EMPTY.model_dump() | fields | kw)


def a_bid(**kw):
    return _bid(
        kw,
        vendor_name="Vendor A Electric",
        base_price=XPriced(quote="Base price: USD 100000", amount="100000", currency="USD"),
        included=[XPriced(quote="Switchgear assembly: included", scope_item_id="gear")],
        exclusions=[
            XExclusion(
                quote="Footnote 1: Remote racking mechanism excluded from base price.",
                scope_item_id="racking",
            )
        ],
        lead_time={"quote": "Lead time: 30 weeks ARO", "min_weeks": 30, "max_weeks": 30},
        freight_terms={"quote": "Freight: FOB factory, freight allowed"},
    )


def b_bid(**kw):
    return _bid(
        kw,
        vendor_name="Vendor B Electric",
        base_price=XPriced(quote="Base price: USD 95000", amount="95000", currency="USD"),
        included=[XPriced(quote="Switchgear assembly: included", scope_item_id="gear")],
        alternates=[
            XPriced(
                quote="Alternate 1: Remote racking mechanism separately priced: USD 5000",
                amount="5000",
                currency="USD",
                scope_item_id="racking",
            )
        ],
        lead_time={
            "quote": "Lead time: 40 weeks after approval of submittals",
            "min_weeks": 40,
            "max_weeks": 40,
        },
    )


def request(**fields):
    return LevelBidsRequest(project_id="p", bid_document_ids=["x"], **({"scope": SCOPE} | fields))


def run(a=None, b=None, fail=(), options=None, **fields):
    """`fields` go on the request; `options` are level_bids keyword arguments."""
    docs = [(record("vendor-a"), pdf(A_TEXT)), (record("vendor-b"), xlsx(B_LINES))]
    llm = FakeLLM({"vendor-a": a or a_bid(), "vendor-b": b or b_bid()}, fail)
    return level_bids(docs, llm, request(**fields), **(options or {}))


def cell(result, bid, scope):
    return next(c for c in result.cells if c.bid_id == bid and c.scope_item_id == scope)


def test_footnote_exclusion_alternate_and_citations():
    result, warnings = run()
    assert not warnings
    excluded = cell(result, "vendor-a", "racking")
    assert excluded.status is ScopeStatus.EXCLUDED and excluded.unpriced_gap
    assert excluded.evidence[0].quote.startswith("Footnote 1") and excluded.evidence[0].page == 1
    alt = cell(result, "vendor-b", "racking")
    assert alt.status is ScopeStatus.PRICED_SEPARATELY and not alt.unpriced_gap
    ref = alt.evidence[0].table_ref
    assert (ref.table_id, ref.sheet, ref.row) == ("t0", "Bid", 3) and alt.evidence[0].verified
    totals = {t.bid_id: t for t in result.totals}
    assert totals["vendor-b"].total == Money(amount=Decimal(100000), currency="USD")  # added once
    assert totals["vendor-a"].total is None and totals["vendor-a"].unpriced_scope_item_ids == [
        "racking"
    ]
    # Vendor A's floor (100000) is not below B's complete 100000, so B wins, but gaps need review.
    rec = result.recommendation
    assert rec.recommended_bid_id == "vendor-b" and rec.needs_human_review
    assert "unpriced" in rec.review_hint
    assert any(a.result_refs[-1].target_id == "racking" for a in result.actions)


def test_unpriced_lowest_bid_abstains_and_user_price_fills_gap():
    cheap_a = a_bid(
        base_price=XPriced(quote="Base price: USD 100000", amount="100000", currency="USD")
    )
    expensive_b = b_bid(
        alternates=[],
        base_price=XPriced(quote="Base price: USD 95000", amount="95000", currency="USD"),
    )
    # B silently omits racking: both have gaps, lowest known (B) is incomplete -> abstain.
    result, _ = run(cheap_a, expensive_b)
    assert cell(result, "vendor-b", "racking").status is ScopeStatus.NOT_MENTIONED
    assert result.recommendation.recommended_bid_id is None
    assert result.recommendation.needs_human_review
    # With user prices both totals are complete and comparable.
    prices = [UserPrice(scope_item_id="racking", price=Money(amount=Decimal(3000), currency="USD"))]
    result, _ = run(cheap_a, expensive_b, user_prices=prices)
    totals = {t.bid_id: t.total.amount for t in result.totals}
    assert totals == {"vendor-a": Decimal(103000), "vendor-b": Decimal(98000)}
    assert result.recommendation.recommended_bid_id == "vendor-b"
    assert result.recommendation.evidence


def test_invented_quote_and_price_are_dropped():
    fake = a_bid(
        base_price=XPriced(quote="Base price: USD 100000", amount="90000", currency="USD"),
        conditions=[{"quote": "Price includes startup by factory engineer"}],
    )
    result, _ = run(fake)
    bid = next(b for b in result.bids if b.bid_id == "vendor-a")
    assert bid.base_price is None and bid.conditions == []
    assert bid.needs_human_review and "not found in the bid" in bid.review_hint
    assert "amount 90000 is not in its quote" in bid.review_hint


def test_clock_start_is_decided_by_code_and_mixed_clocks_need_review():
    result, _ = run()
    clocks = {b.bid_id: b.lead_time.clock_start for b in result.bids}
    assert clocks == {
        "vendor-a": ClockStart.ARO,
        "vendor-b": ClockStart.APPROVED_SUBMITTALS,
    }
    assert "different milestones" in result.recommendation.review_hint
    wrong = a_bid(lead_time={"quote": "Lead time: 30 weeks ARO", "min_weeks": 20, "max_weeks": 20})
    result, _ = run(wrong)
    assert next(b for b in result.bids if b.bid_id == "vendor-a").lead_time is None


def test_unclear_exclusion_becomes_unclear_cell():
    vague = a_bid(
        exclusions=[
            XExclusion(
                quote="Footnote 1: Remote racking mechanism excluded from base price.",
                scope_item_id="racking",
                clear=False,
            )
        ]
    )
    result, _ = run(vague)
    c = cell(result, "vendor-a", "racking")
    assert c.status is ScopeStatus.UNCLEAR and c.unpriced_gap and c.evidence


def test_validators_decide_commercial_terms():
    result, _ = run(required_freight_terms="FOB jobsite", need_by_date=date(2027, 1, 1))
    a = next(b for b in result.bids if b.bid_id == "vendor-a")
    assert a.needs_human_review and "freight terms: not_comparable" in a.review_hint
    assert "price validity: insufficient_data" in a.review_hint


def test_close_totals_need_review():
    prices = [UserPrice(scope_item_id="racking", price=Money(amount=Decimal(1000), currency="USD"))]
    result, _ = run(a_bid(lead_time=None), b_bid(lead_time=None), user_prices=prices)
    rec = result.recommendation
    assert rec.recommended_bid_id == "vendor-b"  # 100000 vs 101000
    assert rec.needs_human_review and "within 2%" in rec.review_hint
    prices[0].price.amount = Decimal(9000)
    rec = run(a_bid(lead_time=None), b_bid(lead_time=None), user_prices=prices)[0].recommendation
    assert rec.recommended_bid_id == "vendor-b" and not rec.needs_human_review


def test_failures_and_bad_input():
    assert isinstance(run(fail=("vendor-a", "vendor-b")), Failure)
    result, warnings = run(fail=("vendor-a",))
    assert [b.bid_id for b in result.bids] == ["vendor-b"]
    assert warnings and result.recommendation.needs_human_review
    bad = run(
        user_prices=[
            UserPrice(scope_item_id="nope", price=Money(amount=Decimal(1), currency="USD"))
        ]
    )
    assert isinstance(bad, Failure) and bad.error.code is ErrorCode.INVALID_INPUT


def test_scope_from_requirements_adds_uncovered_features_only():
    def req(rid, kind):
        return Requirement.model_validate(
            {
                "requirement_id": rid,
                "spec_document_id": "s",
                "kind": kind,
                "subject": rid,
                "text": "t",
                "confidence": 1,
                "needs_human_review": False,
                "evidence": {"document_id": "s", "page": 1, "quote": "q"},
            }
        )

    checklist = [ScopeItem(scope_item_id="gear", description="g", requirement_ids=["2.1-a"])]
    reqs = [
        req("2.1-a", "feature"),
        req("2.2-a", "feature"),
        req("1.4-sd01-x", "document"),
        req("2.3-a", "qualitative"),
    ]
    assert [s.scope_item_id for s in derive_scope(checklist, reqs)] == [
        "gear",
        "2.2-a",
        "1.4-sd01-x",
    ]


@pytest.mark.parametrize("quote,amount", [("Base price: $95,000.00", "95000")])
def test_dollar_sign_is_usd_with_review(quote, amount):
    b = b_bid(base_price=XPriced(quote=quote, amount=amount))
    docs = [(record("vendor-b"), pdf("Vendor B Electric\n" + quote))]
    result, _ = level_bids(docs, FakeLLM({"vendor-b": b}), request(scope=[]))
    bid = result.bids[0]
    assert bid.base_price.price == Money(amount=Decimal(95000), currency="USD")
    assert "currency taken as USD" in bid.review_hint


def test_spec_requirements_join_scope_only_when_asked_and_dates_place_lead_times():
    req = Requirement.model_validate(
        {
            "requirement_id": "2.2.6-a",
            "spec_document_id": "s",
            "kind": "feature",
            "subject": "Arc flash maintenance switch",
            "text": "t",
            "confidence": 1,
            "needs_human_review": False,
            "evidence": {"document_id": "s", "page": 1, "quote": "q"},
        }
    )
    dates = {"order_date": date(2027, 1, 4), "approval_date": date(2027, 3, 1)}
    result, _ = run(options={"requirements": [req]}, **dates)
    assert [s.scope_item_id for s in result.scope] == ["gear", "racking"]
    assert "different milestones" not in (result.recommendation.review_hint or "")
    assert any("arriving 2027-08-02" in r for r in result.recommendation.reasons)  # 30 wk ARO
    options = {"requirements": [req], "include_spec_requirements": True}
    result, _ = run(options=options)
    assert [s.scope_item_id for s in result.scope] == ["gear", "racking", "2.2.6-a"]
    assert cell(result, "vendor-a", "2.2.6-a").status is ScopeStatus.NOT_MENTIONED
