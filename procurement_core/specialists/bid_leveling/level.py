"""Put bids on a common scope. Gaps are flagged, never priced by the system."""

from decimal import Decimal

from procurement_core.schemas.bids import (
    Bid,
    LeveledCell,
    LeveledTotal,
    ScopeItem,
    ScopeStatus,
    UserPrice,
)
from procurement_core.schemas.common import Money
from procurement_core.schemas.requirements import Requirement, RequirementKind
from procurement_core.validators.commercial import validate_exclusions

SCOPE_KINDS = (RequirementKind.FEATURE, RequirementKind.DOCUMENT)


def derive_scope(checklist: list[ScopeItem], requirements: list[Requirement]) -> list[ScopeItem]:
    """The user's checklist, plus each feature or document requirement it does not cover."""
    ids = {s.scope_item_id for s in checklist}
    covered = {rid for s in checklist for rid in s.requirement_ids}
    extra = [
        ScopeItem(
            scope_item_id=r.requirement_id,
            description=r.subject,
            requirement_ids=[r.requirement_id],
        )
        for r in requirements
        if r.kind in SCOPE_KINDS and r.requirement_id not in covered | ids
    ]
    return [*checklist, *extra]


def level(
    bids: list[Bid],
    scope: list[ScopeItem],
    user_prices: list[UserPrice],
    unclear: set[tuple[str, str]] = frozenset(),
) -> tuple[list[LeveledCell], list[LeveledTotal]]:
    """Build the matrix. `unclear` holds (bid_id, scope_item_id) links code could not confirm."""
    cells, totals = [], []
    for bid in bids:
        row = [
            _cell(bid, item, user_prices, (bid.bid_id, item.scope_item_id) in unclear)
            for item in scope
        ]
        cells += row
        gaps = [c.scope_item_id for c in row if c.unpriced_gap]
        total = known_total(bid, row)
        totals.append(
            LeveledTotal(
                bid_id=bid.bid_id,
                total=None if gaps else total,
                complete=total is not None and not gaps,
                unpriced_scope_item_ids=gaps,
            )
        )
    return cells, totals


def known_total(bid: Bid, row: list[LeveledCell]) -> Money | None:
    """Base price plus stated alternates and user prices for scope outside the base.

    None without a verified base price or when currencies differ. With gaps it is a lower bound.
    """
    if bid.base_price is None or bid.base_price.price is None:
        return None
    adds = [
        c.stated_price or c.user_price.price
        for c in row
        if c.status is not ScopeStatus.INCLUDED and (c.stated_price or c.user_price)
    ]
    money = [bid.base_price.price, *adds]
    if len({m.currency for m in money}) > 1:
        return None
    return Money(amount=sum((m.amount for m in money), Decimal(0)), currency=money[0].currency)


def _cell(bid: Bid, item: ScopeItem, user_prices: list[UserPrice], unclear: bool) -> LeveledCell:
    sid = item.scope_item_id
    included = [i for i in bid.items if i.scope_item_id == sid]
    alternates = [a for a in bid.alternates if a.scope_item_id == sid]
    exclusions = [e for e in bid.exclusions if e.scope_item_id == sid]
    excluded = validate_exclusions(item, bid.exclusions).outcome == "fail"
    stated = None
    if alternates:
        # An item excluded from the base but offered as an alternate is priced separately.
        status = ScopeStatus.PRICED_SEPARATELY
        stated = next((a.price for a in alternates if a.price), None)
    elif excluded and (included or unclear):
        status = ScopeStatus.UNCLEAR
    elif excluded:
        status = ScopeStatus.EXCLUDED
    elif included:
        status = ScopeStatus.INCLUDED
    else:
        status = ScopeStatus.NOT_MENTIONED
    user = None
    if status is not ScopeStatus.INCLUDED and stated is None:
        user = _user_price(user_prices, sid, bid.vendor_id)
    evidence = [e for x in (*alternates, *exclusions, *included) for e in x.evidence]
    if status is ScopeStatus.INCLUDED:
        stated = next((i.price for i in included if i.price), None)
    return LeveledCell(
        scope_item_id=sid,
        bid_id=bid.bid_id,
        status=status,
        stated_price=stated,
        user_price=user,
        unpriced_gap=status is not ScopeStatus.INCLUDED and stated is None and user is None,
        evidence=evidence if status is not ScopeStatus.NOT_MENTIONED else [],
    )


def _user_price(prices: list[UserPrice], scope_item_id: str, vendor_id: str) -> UserPrice | None:
    """A vendor-specific price wins over one for every vendor."""
    matching = [p for p in prices if p.scope_item_id == scope_item_id]
    return next((p for p in matching if p.vendor_id == vendor_id), None) or next(
        (p for p in matching if p.vendor_id is None), None
    )
