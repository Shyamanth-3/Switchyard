"""Read bids into structured form.

The LLM only proposes quotes and values. Code finds each quote in the parsed bid, verifies it,
checks every number, date and currency against the quote, and drops what it cannot support.
"""

import json
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from pydantic import BaseModel, field_validator

from procurement_core.evidence.verify import contains, verify_evidence
from procurement_core.llm.client import LLMClient
from procurement_core.schemas.bids import (
    Allowance,
    Alternate,
    Bid,
    CitedTerm,
    ClockStart,
    Condition,
    Exclusion,
    LeadTime,
    PricedItem,
    PriceValidity,
    ScopeItem,
)
from procurement_core.schemas.common import (
    Evidence,
    Failure,
    Money,
    ParagraphRef,
    RunStats,
    TableRef,
    Warning,
)
from procurement_core.schemas.documents import DocumentRecord, ParsedDocument

PROMPT_FILE = Path(__file__).with_name("prompt_v1.txt")
BIDS_PER_CALL = 3
MAX_OUTPUT_TOKENS = 4096
STEP = "extract_bids"

Group = list[tuple[DocumentRecord, ParsedDocument]]


# ---- what the LLM may propose ------------------------------------------------------------


class XLine(BaseModel):
    quote: str
    description: str | None = None
    scope_item_id: str | None = None


class XPriced(XLine):
    amount: str | None = None
    currency: str | None = None


class XExclusion(XLine):
    clear: bool = True


class XValidity(BaseModel):
    quote: str
    valid_days: int | None = None
    valid_until: date | None = None


class XLeadTime(BaseModel):
    quote: str
    min_weeks: float
    max_weeks: float


class XQuote(BaseModel):
    quote: str


class XBid(BaseModel):
    """Every field is required, so the model has to consider each one; null means not stated."""

    vendor_name: str | None
    bid_date: date | None
    bid_date_quote: str | None
    base_price: XPriced | None
    included: list[XPriced]
    exclusions: list[XExclusion]
    conditions: list[XLine]
    alternates: list[XPriced]
    allowances: list[XPriced]
    price_validity: XValidity | None
    freight_terms: XQuote | None
    payment_terms: XQuote | None
    lead_time: XLeadTime | None

    @field_validator("vendor_name")
    @classmethod
    def _one_name(cls, value: str | None) -> str | None:
        if value and ("\n" in value.strip() or len(value) > 100):
            raise ValueError("vendor_name is only the bidder's name, one short line")
        return value

    def size(self) -> int:
        """How many things this proposal quotes."""
        lists = self.included + self.exclusions + self.conditions + self.alternates
        singles = [self.base_price, self.price_validity, self.freight_terms, self.lead_time]
        return len(lists) + len(self.allowances) + sum(x is not None for x in singles)


EMPTY = XBid.model_validate(
    dict.fromkeys(XBid.model_fields)
    | {k: [] for k in ("included", "exclusions", "conditions", "alternates", "allowances")}
)


@dataclass
class Extraction:
    """All bids that could be read, plus what code learned while checking them."""

    bids: list[Bid] = field(default_factory=list)
    bid_dates: dict[str, date] = field(default_factory=dict)
    unclear: set[tuple[str, str]] = field(default_factory=set)  # (bid_id, scope_item_id)
    warnings: list[Warning] = field(default_factory=list)
    stats: list[RunStats] = field(default_factory=list)
    unread: list[str] = field(default_factory=list)  # bid IDs the LLM could not read


# ---- entry point -------------------------------------------------------------------------


def group_by_vendor(documents: Group) -> dict[str, Group]:
    """One bid per vendor. A document with no vendor is its own bid."""
    groups: dict[str, Group] = {}
    for record, parsed in documents:
        groups.setdefault(record.vendor_id or record.document_id, []).append((record, parsed))
    return groups


def extract_bids(
    groups: dict[str, Group],
    scope: list[ScopeItem],
    llm: LLMClient,
    *,
    trace_id: str,
    run_id: str,
) -> Extraction | Failure:
    """Extract every vendor's cited bid terms. A Failure only if no bid could be read."""
    out = Extraction()
    system = PROMPT_FILE.read_text(encoding="utf-8") + "\nSCOPE ITEMS:\n"
    system += json.dumps([{"id": s.scope_item_id, "description": s.description} for s in scope])
    batches = llm.complete_batches(
        system=system,
        items={bid_id: render(group) for bid_id, group in groups.items()},
        schema=XBid,
        size=BIDS_PER_CALL,
        trace_id=trace_id,
        run_id=run_id,
        step=STEP,
        max_tokens=MAX_OUTPUT_TOKENS,
    )
    failures = []
    for batch in batches:
        if isinstance(batch.response, Failure):
            failures.append(batch.response)
            out.unread += batch.ids
            out.warnings.append(
                Warning(
                    code=batch.response.error.code,
                    message=f"Bid not read ({batch.response.error.message}): "
                    + ", ".join(batch.ids),
                )
            )
            continue
        out.stats.append(batch.response.stats)
        for item in batch.response.value.items:
            # Asked for one result; if the model splits it, keep the fullest.
            proposal = max(item.results, key=XBid.size, default=EMPTY)
            _Checker(item.id, groups[item.id], scope, out).build(proposal)
    if failures and not out.bids:
        return failures[0]
    return out


def render(group: Group) -> str:
    """Bid text for the prompt. No document IDs, so equal files give equal prompts."""
    parts = []
    for record, parsed in group:
        parts.append(f"=== {record.filename} ===")
        parts += [f"--- page {p.page} ---\n{p.normalized_text}" for p in parsed.pages]
        for table in parsed.tables:
            parts.append(f"--- sheet {table.sheet or table.table_id} ---")
            parts += [" | ".join(row) for row in _rows(table).values()]
        parts += [b.text for b in parsed.blocks]
    return "\n".join(parts)


def _rows(table) -> dict[int, list[str]]:
    rows: dict[int, list[str]] = {}
    for cell in sorted(table.cells, key=lambda c: (c.row, c.col)):
        rows.setdefault(cell.row, []).append(cell.text)
    return rows


# ---- checking ----------------------------------------------------------------------------

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_WEEKS_PER = {"week": 1.0, "wk": 1.0, "day": 1 / 7, "month": 52 / 12}
_ARO = re.compile(
    r"\bARO\b|receipt of (?:the |purchase )?(?:order|PO)\b|after (?:the )?order", re.I
)
_APPROVED = re.compile(
    r"approv\w*\s+(?:of\s+)?(?:the\s+)?(?:submittals?|shop drawings?|drawings?)"
    r"|(?:submittals?|drawings?)\s+(?:are\s+|is\s+)?approv",
    re.I,
)
_WORD = re.compile(r"[a-z]{4,}")


def _numbers(text: str) -> set[Decimal]:
    found = set()
    for n in _NUMBER.findall(text):
        try:
            found.add(Decimal(n.replace(",", "")))
        except InvalidOperation:
            pass
    return found


def _stems(text: str) -> set[str]:
    return {w[:5] for w in _WORD.findall(text.lower())}


def _date_in(value: date, quote: str) -> bool:
    # ponytail: checks year and day number only; a full date parser if formats cause misses
    return str(value.year) in quote and value.day in _numbers(quote)


class _Checker:
    """Turns one LLM proposal into a Bid, keeping only what the bid text supports."""

    def __init__(self, bid_id: str, group: Group, scope: list[ScopeItem], out: Extraction):
        self.bid_id, self.group, self.out = bid_id, group, out
        self.scope = {s.scope_item_id: s for s in scope}
        self.text = "\n".join(render([g]) for g in group)
        self.proposed = self.kept = 0
        self.ocr = False
        self.problems: list[str] = []

    # -- evidence --

    def cite(self, quote: str | None, what: str) -> Evidence | None:
        """Find the quote in this vendor's documents and return verified evidence."""
        if not quote or not quote.strip():
            return None
        self.proposed += 1
        quote = " ".join(quote.replace(" | ", " ").split())
        for record, parsed in self.group:
            for evidence, text in _places(record, parsed):
                if contains(text, quote):
                    evidence = verify_evidence(evidence.model_copy(update={"quote": quote}), parsed)
                    if evidence.verified:
                        self.kept += 1
                        self.ocr |= evidence.used_ocr
                        return evidence
        self.problems.append(f"{what} quote not found in the bid, dropped: {quote[:80]!r}")
        return None

    def money(self, x: XPriced, quote: str, what: str) -> Money | None:
        if not x.amount:
            return None
        try:
            amount = Decimal(x.amount.replace(",", "").replace("$", "").strip())
        except InvalidOperation:
            amount = None
        if amount is None or amount not in _numbers(quote):
            self.problems.append(f"{what} amount {x.amount} is not in its quote; left unpriced")
            return None
        currency = (x.currency or "").strip().upper()
        if re.fullmatch(r"[A-Z]{3}", currency) and re.search(rf"\b{currency}\b", self.text):
            return Money(amount=amount, currency=currency)
        if currency in ("", "USD") and "$" in quote:
            self.problems.append(f"{what}: currency taken as USD from '$'; confirm")
            return Money(amount=amount, currency="USD")
        self.problems.append(f"{what}: currency not stated in the bid; left unpriced")
        return None

    def link(self, x: XLine) -> str | None:
        if x.scope_item_id is None or x.scope_item_id in self.scope:
            return x.scope_item_id
        self.problems.append(f"unknown scope item {x.scope_item_id!r} ignored")
        return None

    # -- fields --

    def build(self, x: XBid) -> None:
        bid_id, out = self.bid_id, self.out
        base = self.priced(x.base_price, PricedItem, "base price") if x.base_price else None
        if base is not None and base.price is None:
            base = None
        items = [i for i in (self.priced(p, PricedItem, "included item") for p in x.included) if i]
        alternates = [
            a for a in (self.priced(p, Alternate, "alternate") for p in x.alternates) if a
        ]
        allowances = [
            a for a in (self.priced(p, Allowance, "allowance") for p in x.allowances) if a
        ]
        exclusions = []
        for e in x.exclusions:
            if evidence := self.cite(e.quote, "exclusion"):
                scope_id = self.link(e)
                exclusions.append(
                    Exclusion(
                        description=e.description or evidence.quote,
                        scope_item_id=scope_id,
                        evidence=[evidence],
                    )
                )
                if scope_id and not self.covers(scope_id, evidence.quote, e.clear):
                    out.unclear.add((bid_id, scope_id))
        conditions = [
            Condition(description=c.description or ev.quote, evidence=[ev])
            for c in x.conditions
            if (ev := self.cite(c.quote, "condition"))
        ]
        freight = self.term(x.freight_terms, "freight terms")
        payment = self.term(x.payment_terms, "payment terms")
        validity = self.validity(x.price_validity)
        lead_time = self.lead_time(x.lead_time)
        if x.bid_date and (ev := self.cite(x.bid_date_quote, "bid date")):
            if _date_in(x.bid_date, ev.quote):
                out.bid_dates[bid_id] = x.bid_date
            else:
                self.problems.append("bid date does not match its quote; not used")
        if base is None:
            self.problems.append("no verified base price")

        record = self.group[0][0]
        name = x.vendor_name.strip() if x.vendor_name else ""
        if not name or not contains(self.text, name):
            self.problems.append("vendor name not found in the bid; using the vendor ID")
            name = record.vendor_id or record.document_id
        if self.ocr:
            self.problems.append("some quotes were read by OCR")
        verified = self.kept / self.proposed if self.proposed else 0.0
        # ponytail: untuned weights, published here; tune on evals/dev
        confidence = 0.5 * verified + 0.3 * (base is not None) + 0.2 * (not self.problems)
        files = ", ".join(r.filename for r, _ in self.group)
        out.bids.append(
            Bid(
                bid_id=bid_id,
                vendor_id=record.vendor_id or record.document_id,
                vendor_name=name,
                document_ids=[r.document_id for r, _ in self.group],
                base_price=base,
                items=items,
                exclusions=exclusions,
                conditions=conditions,
                alternates=alternates,
                allowances=allowances,
                price_validity=validity,
                freight_terms=freight,
                payment_terms=payment,
                lead_time=lead_time,
                confidence=round(confidence, 3),
                needs_human_review=bool(self.problems),
                review_hint=f"Check {name}'s bid ({files}): " + "; ".join(self.problems)
                if self.problems
                else None,
            )
        )

    def priced(self, x: XPriced, model, what: str):
        evidence = self.cite(x.quote, what)
        if evidence is None:
            return None
        return model(
            description=x.description or evidence.quote,
            price=self.money(x, evidence.quote, what),
            scope_item_id=self.link(x),
            evidence=[evidence],
        )

    def covers(self, scope_id: str, quote: str, clear: bool) -> bool:
        """Clear only if the LLM is sure and the quote shares a word with the scope item."""
        if not clear:
            self.problems.append(f"exclusion may cover only part of {scope_id!r}: {quote[:80]!r}")
            return False
        if not _stems(quote) & _stems(self.scope[scope_id].description):
            self.problems.append(f"exclusion does not name {scope_id!r}: {quote[:80]!r}")
            return False
        return True

    def term(self, x: XQuote | None, what: str) -> CitedTerm | None:
        evidence = self.cite(x.quote, what) if x else None
        return CitedTerm(text=evidence.quote, evidence=[evidence]) if evidence else None

    def validity(self, x: XValidity | None) -> PriceValidity | None:
        evidence = self.cite(x.quote, "price validity") if x else None
        if evidence is None:
            return None
        days = x.valid_days if x.valid_days and x.valid_days in _numbers(evidence.quote) else None
        until = x.valid_until if x.valid_until and _date_in(x.valid_until, evidence.quote) else None
        if days is None and until is None:
            self.problems.append("price validity period not found in its quote")
            return None
        return PriceValidity(valid_days=days, valid_until=until, evidence=[evidence])

    def lead_time(self, x: XLeadTime | None) -> LeadTime | None:
        evidence = self.cite(x.quote, "lead time") if x else None
        if evidence is None:
            return None
        quote = evidence.quote.lower()
        factors = [f for unit, f in _WEEKS_PER.items() if unit in quote]
        numbers = [float(n) for n in _numbers(quote)]

        def stated(weeks: float) -> bool:
            return any(abs(n * f - weeks) <= 0.03 * max(weeks, 1) for n in numbers for f in factors)

        if not (stated(x.min_weeks) and stated(x.max_weeks)) or x.min_weeks > x.max_weeks:
            self.problems.append(f"lead time does not match its quote: {evidence.quote[:80]!r}")
            return None
        aro, approved = bool(_ARO.search(quote)), bool(_APPROVED.search(quote))
        if aro and approved:
            clock = ClockStart.OTHER
            self.problems.append("lead time names both order and submittal approval; check")
        elif approved:
            clock = ClockStart.APPROVED_SUBMITTALS
        elif aro:
            clock = ClockStart.ARO
        else:
            clock = ClockStart.NOT_STATED
            self.problems.append("lead time does not say when its clock starts")
        return LeadTime(
            min_weeks=x.min_weeks, max_weeks=x.max_weeks, clock_start=clock, evidence=[evidence]
        )


def _places(record: DocumentRecord, parsed: ParsedDocument):
    """Every place a quote can be cited: pages, spreadsheet rows, then paragraphs."""
    doc = record.document_id
    for page in parsed.pages:
        yield Evidence(document_id=doc, page=page.page, quote="-"), page.normalized_text
    for table in parsed.tables:
        for row, cells in _rows(table).items():
            ref = TableRef(
                table_id=table.table_id,
                row=row,
                sheet=table.sheet,
                pages=[table.page] if table.page else [],
            )
            yield (
                Evidence(document_id=doc, page=table.page, table_ref=ref, quote="-"),
                " ".join(cells),
            )
    for block in parsed.blocks:
        if block.paragraph_index is not None:
            ref = ParagraphRef(
                section_number=block.section_number, paragraph_index=block.paragraph_index
            )
            yield Evidence(document_id=doc, paragraph_ref=ref, quote="-"), block.text
