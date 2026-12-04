"""Award recommendation: code ranks verified prices; it never fills a gap."""

from decimal import Decimal

from procurement_core.schemas.bids import (
    AwardRecommendation,
    Bid,
    LeveledCell,
    LeveledTotal,
    ScopeStatus,
)
from procurement_core.schemas.common import Money

from .level import known_total

CLOSE_MARGIN = Decimal("0.02")  # runner-up within 2% of the lowest total needs a human
PRICE_ONLY = "Ranked on price and commercial terms only; confirm technical compliance before award."


def money(m: Money) -> str:
    return f"{m.currency} {m.amount:,.2f}"


def recommend(
    bids: list[Bid],
    cells: list[LeveledCell],
    totals: list[LeveledTotal],
    concerns: list[str] = (),
    notes: list[str] = (),
) -> AwardRecommendation:
    """Recommend the lowest complete leveled total, or hand off to a human.

    `concerns` are reasons from other checks that require review; `notes` are extra reasons.
    """
    names = {b.bid_id: b.vendor_name for b in bids}
    complete = {t.bid_id: t.complete for t in totals}
    floor = {b.bid_id: known_total(b, [c for c in cells if c.bid_id == b.bid_id]) for b in bids}
    # On a tie the complete bid goes first: an incomplete one can only get more expensive.
    ranked = sorted(
        (m.amount, not complete[bid_id], bid_id) for bid_id, m in floor.items() if m is not None
    )
    priced = [(amount, bid_id) for amount, _, bid_id in ranked]
    review = list(concerns)
    unpriced = [b.bid_id for b in bids if floor[b.bid_id] is None]
    gaps = [t for t in totals if t.unpriced_scope_item_ids]
    for t in gaps:
        review.append(
            f"{names[t.bid_id]} has unpriced scope: {', '.join(t.unpriced_scope_item_ids)}"
        )
    if any(c.status is ScopeStatus.UNCLEAR for c in cells):
        review.append("some scope coverage is unclear")

    def abstain(reason: str) -> AwardRecommendation:
        return AwardRecommendation(
            recommended_bid_id=None,
            reasons=[reason, *notes, PRICE_ONLY],
            confidence=0.0,
            needs_human_review=True,
            review_hint="; ".join([reason, *review]),
        )

    if len({floor[b].currency for _, b in priced}) > 1:
        return abstain("Bids are in different currencies; totals are not comparable.")
    if not priced:
        return abstain("No bid has a verified base price.")
    best_amount, best = priced[0]
    if not complete[best]:
        return abstain(
            f"The lowest known price ({names[best]}, {money(floor[best])}) leaves scope unpriced; "
            "price the gaps or enter your own prices to compare fairly."
        )
    reasons = [f"Lowest leveled total: {names[best]} at {money(floor[best])}."]
    margin = None
    if len(priced) > 1:
        runner_amount, runner = priced[1]
        margin = (runner_amount - best_amount) / best_amount if best_amount else Decimal(0)
        bound = "" if complete[runner] else " (a lower bound: it has unpriced gaps)"
        reasons.append(
            f"Next: {names[runner]} at {money(floor[runner])}{bound}, {margin:.1%} higher."
        )
        if margin < CLOSE_MARGIN:
            review.append(f"totals are within {CLOSE_MARGIN:.0%} of each other")
    if unpriced:
        review.append(
            "no verified base price for " + ", ".join(names[b] for b in unpriced) + "; not ranked"
        )
    winner = next(b for b in bids if b.bid_id == best)
    if winner.needs_human_review:
        review.append(winner.review_hint or f"{winner.vendor_name}'s bid needs review")
    evidence = [*winner.base_price.evidence]
    evidence += [
        e
        for c in cells
        if c.bid_id == best and c.status is ScopeStatus.PRICED_SEPARATELY
        for e in c.evidence
    ]
    # ponytail: untuned weights from evidence signals; tune on evals/dev
    margin_signal = 1.0 if margin is None else float(min(margin / Decimal("0.10"), Decimal(1)))
    confidence = (
        0.4 * winner.confidence + 0.3 * margin_signal + 0.2 * (not gaps) + 0.1 * (not unpriced)
    )
    return AwardRecommendation(
        recommended_bid_id=best,
        reasons=[*reasons, *notes, PRICE_ONLY],
        evidence=evidence,
        confidence=round(confidence * (0.6 if review else 1.0), 3),
        needs_human_review=bool(review),
        review_hint="; ".join(review) if review else None,
    )
