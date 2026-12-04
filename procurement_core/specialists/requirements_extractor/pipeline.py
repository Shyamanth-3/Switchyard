"""Spec to atomic requirements.

The LLM only proposes. Code checks every quote, number, unit and standard against the spec text,
assigns the ID and scores confidence.
"""

import re
import time
import uuid
from pathlib import Path
from typing import Literal

import pint
from pydantic import BaseModel, Field

from procurement_core.evidence.verify import quote_exists, verify_evidence
from procurement_core.llm import client as llm_client
from procurement_core.llm.client import LLMClient
from procurement_core.observability.tracing import new_trace_id
from procurement_core.observability.tracing import record as trace
from procurement_core.schemas.common import (
    ActionItem,
    Confidence,
    ConfidenceSignal,
    ErrorCode,
    Evidence,
    Failure,
    ResultRef,
    RunStats,
    Warning,
)
from procurement_core.schemas.documents import DocumentRecord, ParsedDocument
from procurement_core.schemas.requirements import (
    Comparator,
    InheritedBasis,
    MeasurementBasis,
    Requirement,
    RequirementKind,
    RequirementSet,
    StatedValue,
)
from procurement_core.specialists.requirements_extractor import limits
from procurement_core.specialists.requirements_extractor.sections import (
    Line,
    Unit,
    document_name,
    flat,
    split_units,
)

PROMPT_FILE = Path(llm_client.__file__).parent / "prompts" / "requirements_extractor_v1.txt"
UNITS_PER_CALL = 10  # more does not fit in the output of small free-tier models
MAX_OUTPUT_TOKENS = 4096
STEP = "extract_requirements"
_UNITS = pint.UnitRegistry()
_NUMBER = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?")


class ExtractedRequirement(BaseModel):
    """What the LLM may propose. Every field is checked before use."""

    quote: str
    subject: str = Field(min_length=1)
    kind: RequirementKind
    value_text: str | None = None
    value_min: float | None = None
    value_max: float | None = None
    unit: str | None = None
    comparator: Comparator | None = None
    voltage_v: float | None = None
    duration_s: float | None = None
    current_type: Literal["ac", "dc"] | None = None
    frequency_hz: float | None = None
    test_standard: str | None = None
    rating_term: str | None = None
    standards: list[str] = Field(default_factory=list)
    condition: str | None = None


def extract_requirements(
    record: DocumentRecord, document: ParsedDocument, llm: LLMClient
) -> tuple[RequirementSet, list[Warning]] | Failure:
    """Extract cited requirements from Part 2 and the submittals list.

    Returns a Failure only when no section could be read by the LLM. If some calls fail, the
    warnings name the paragraphs that were not read.
    """
    started = time.monotonic()
    run_id, trace_id = uuid.uuid4().hex, new_trace_id()
    warnings = [
        Warning(
            code=ErrorCode.PAGE_UNREADABLE,
            message=f"Page {p.page} could not be read; its requirements are not included",
            document_id=record.document_id,
            page=p.page,
        )
        for p in document.pages
        if not p.readable
    ]
    units = split_units(document)
    if not units:
        warnings.append(
            _warning(record, "No numbered Part 2 or submittals text was found in this spec")
        )

    found: list[Requirement] = []
    used: set[str] = set()
    text_units: dict[str, Unit] = {}
    for unit in units:
        if not unit.sd:
            text_units[_unique(unit.base_id, text_units)] = unit
        elif document_name(unit):
            found.append(_submittal(record, document, unit, used, warnings))
    found = [r for r in found if r is not None]

    responses = llm.complete_batches(
        system=PROMPT_FILE.read_text(encoding="utf-8"),
        items={uid: _render(u) for uid, u in text_units.items()},
        schema=ExtractedRequirement,
        size=UNITS_PER_CALL,
        trace_id=trace_id,
        run_id=run_id,
        step=STEP,
        max_tokens=MAX_OUTPUT_TOKENS,
    )
    rules: dict[str, str] = {}
    stats: list[RunStats] = []
    failures: list[Failure] = []
    for batch in responses:
        if isinstance(batch.response, Failure):
            failures.append(batch.response)
            warnings.append(
                _warning(
                    record,
                    f"Not read ({batch.response.error.message}): {', '.join(batch.ids)}",
                    code=batch.response.error.code,
                    ids=batch.ids,
                )
            )
            continue
        stats.append(batch.response.stats)
        for item in batch.response.value.items:
            unit = text_units[item.id]
            found += _from_unit(
                record,
                document,
                unit,
                [u for u in units if u.section == unit.section and not u.sd],
                item.id,
                item.results,
                used,
                warnings,
                rules,
            )
    if failures and len(failures) == len(responses):
        return failures[0]

    trace(trace_id, run_id, "limit_rules", RunStats(latency_seconds=0), 0, False, rules=rules)
    order = {u.base_id: i for i, u in enumerate(units)}
    found.sort(key=lambda r: _position(r.requirement_id, order))
    return (
        RequirementSet(
            run_id=run_id,
            trace_id=trace_id,
            actions=_actions(found),
            stats=_total(stats, time.monotonic() - started),
            spec_document_id=record.document_id,
            requirements=found,
        ),
        warnings,
    )


def _render(unit: Unit) -> str:
    context = f"CONTEXT section {unit.section}: {unit.title}"
    if unit.intro:
        context += f"\nCONTEXT lead-in: {unit.intro}"
    return f"{context}\n\n{unit.text}"


def _position(requirement_id: str, order: dict[str, int]) -> int:
    while requirement_id not in order and "-" in requirement_id:
        requirement_id = requirement_id.rpartition("-")[0]
    return order.get(requirement_id, len(order))


def _unique(wanted: str, used, label: str = "repeat") -> str:
    """Keep IDs unique when a spec repeats a paragraph number or document name."""
    candidate, n = wanted, 2
    while candidate in used:
        candidate, n = f"{wanted}-{label}{n}", n + 1
    return candidate


def _warning(record, message, code=ErrorCode.INSUFFICIENT_EVIDENCE, ids=()) -> Warning:
    return Warning(
        code=code,
        message=message,
        document_id=record.document_id,
        affected_requirement_ids=list(ids),
    )


# ---- evidence ----------------------------------------------------------------------------


def _at(document_id: str, line: Line, quote: str) -> Evidence | None:
    if line.page is None and line.paragraph is None:
        return None
    return Evidence(
        document_id=document_id,
        page=line.page,
        paragraph_ref=line.paragraph if line.page is None else None,
        section_path=line.section_path,
        quote=quote,
        used_ocr=line.ocr,
    )


def _locate(
    record: DocumentRecord, document: ParsedDocument, unit: Unit, quote: str
) -> tuple[Evidence | None, bool]:
    """Return verified evidence and whether the full quote sits in one place.

    A quote that runs over a page break is cited by its longest opening on one page.
    """
    places = list(
        {(x.page, x.paragraph and x.paragraph.paragraph_index): x for x in unit.lines}.values()
    )
    words = quote.split()
    for size in range(len(words), min(len(words), 4) - 1, -1):
        for line in places:
            evidence = _at(record.document_id, line, " ".join(words[:size]))
            if evidence and quote_exists(document, evidence):
                return verify_evidence(evidence, document), size == len(words)
        if len(places) == 1:
            break
    return None, False


def _brackets(text: str) -> list[tuple[int, int]]:
    """Return outermost [..] spans. An unclosed bracket runs to the end."""
    spans, depth, start = [], 0, 0
    for i, char in enumerate(text):
        if char == "[":
            start = i if depth == 0 else start
            depth += 1
        elif char == "]" and depth:
            depth -= 1
            if depth == 0:
                spans.append((start, i + 1))
    return spans + ([(start, len(text))] if depth else [])


def _options(unit: Unit, start: int, end: int) -> list[str]:
    """Return the undecided choices that touch this part of the paragraph."""
    text = unit.text
    options = [text[a:b] for a, b in _brackets(text) if a < end and b > start]
    if unit.optional:
        options.append(f"include or delete this whole paragraph: {text[:80]}")
    return options


# ---- building requirements ---------------------------------------------------------------


def _score(**signals: tuple[float, float, str]) -> Confidence:
    # ponytail: untuned weights; switch to evidence.confidence.score when CC-3 builds it
    items = [
        ConfidenceSignal(name=n, value=v, weight=w, reason=r) for n, (v, w, r) in signals.items()
    ]
    total = sum(s.weight for s in items)
    return Confidence(score=sum(s.value * s.weight for s in items) / total, signals=items)


def _review(
    unit: Unit,
    evidence: Evidence,
    whole: bool,
    options: list[str],
    problems: list[str],
    inherited: list[InheritedBasis] = (),
):
    """Return confidence and review fields from evidence signals only."""
    ocr = evidence.used_ocr or any(i.evidence.used_ocr for i in inherited)
    score = _score(
        quote=(1.0 if whole else 0.5, 0.4, "quote found in the spec; half if a page cuts it"),
        fields=(0.0 if problems else 1.0, 0.3, "every value was found in the quote"),
        options=(0.0 if options else 1.0, 0.15, "no bracketed choice is open"),
        # Lowers the score slightly; it is not a reason for review.
        basis=(0.5 if inherited else 1.0, 0.1, "the basis is stated with the value"),
        parsing=(0.5 if ocr else 1.0, 0.15, "page text was read directly, not by OCR"),
    ).score
    reasons = list(problems)
    if not whole:
        reasons.append("the quote continues past the cited page")
    if options:
        reasons.append("choose the bracketed option(s): " + "; ".join(options))
    if ocr:
        reasons.append("the page was read by OCR")
    where = f"page {evidence.page}" if evidence.page else f"paragraph {unit.section}"
    hint = f"Check {unit.section} on {where}: {'; '.join(reasons)}" if reasons else None
    return {"confidence": score, "needs_human_review": bool(reasons), "review_hint": hint}


def _submittal(record, document, unit: Unit, used: set[str], warnings) -> Requirement | None:
    """A line of the submittals list is a required document. No LLM needed."""
    evidence, whole = _locate(record, document, unit, unit.text)
    if evidence is None:
        warnings.append(_warning(record, "Submittal line could not be cited", ids=[unit.base_id]))
        return None
    options = _options(unit, 0, len(unit.text))
    rid = _unique(unit.base_id, used, label="")
    used.add(rid)
    return Requirement(
        requirement_id=rid,
        spec_document_id=record.document_id,
        paragraph=unit.section,
        kind=RequirementKind.DOCUMENT,
        subject=document_name(unit),
        text=unit.text,
        unresolved_options=options,
        evidence=evidence,
        **_review(unit, evidence, whole, options, []),
    )


def _from_unit(
    record,
    document,
    unit: Unit,
    siblings: list[Unit],
    base_id: str,
    results: list[ExtractedRequirement],
    used,
    warnings,
    rules,
) -> list[Requirement]:
    kept = []
    for r in results:
        quote = flat(r.quote)
        start = unit.text.find(quote) if quote else -1
        evidence, whole = _locate(record, document, unit, quote) if start >= 0 else (None, False)
        if evidence is None:
            warnings.append(
                _warning(
                    record,
                    f"Dropped a proposed requirement in {base_id}: its quote is not in the spec. "
                    f"Read this paragraph by hand",
                    ids=[base_id],
                )
            )
            continue
        kept.append((start, r, quote, evidence, whole))
    kept.sort(key=lambda k: (k[0], k[1].kind is RequirementKind.NUMERIC))

    out = []
    for n, (start, r, quote, evidence, whole) in enumerate(kept, 1):
        rid = _unique(base_id if len(kept) == 1 else f"{base_id}-{n}", used)
        used.add(rid)
        options = _options(unit, start, start + len(quote))
        inherited = []
        fields, problems, rule = _checked(r, quote, unit.text, bool(options))
        if rule:
            rules[rid] = rule
            inherited = _inherit(record, document, unit, siblings, fields["value"])
        out.append(
            Requirement(
                requirement_id=rid,
                spec_document_id=record.document_id,
                paragraph=unit.section,
                subject=r.subject.strip() or quote[:80],
                text=quote,
                or_equal_allowed=bool(re.search(r"\bor (approved )?equal\b", quote, re.I)),
                unresolved_options=options,
                evidence=evidence,
                inherited_basis=inherited,
                **fields,
                **_review(unit, evidence, whole, options, problems, inherited),
            )
        )
    return out


# Only a system or rated voltage: a 120 V control voltage is not the basis of a rating.
_SYSTEM_VOLTAGE = re.compile(
    r"([0-9]{2,6})Y/[0-9]{2,6}"
    r"|(?:voltage rating|rated voltage|system voltage|nominal voltage)[^0-9.;]{0,20}([0-9]{2,6})"
    r"(?= ?(?:V|volts?)(?![A-Za-z]))",
    re.I,
)
_HERTZ = re.compile(r"([0-9]{2,3}) ?(?:Hz|hertz)(?![A-Za-z])", re.I)


def _inherit(
    record, document, unit: Unit, siblings: list[Unit], value: StatedValue | None
) -> list[InheritedBasis]:
    """Fill a current rating's voltage and frequency from the same parent paragraph, in place.

    Duration is never inherited: one rating's test time says nothing about another rating.
    Nothing is inherited when the paragraph gives two different voltages or an open choice.
    """
    if value is None or value.basis.voltage_v is not None or not _is_current(value.unit):
        return []
    sources = []
    for other in siblings:
        for m in _SYSTEM_VOLTAGE.finditer(other.text):
            sources.append((float(m[1] or m[2]), other))
    if len({v for v, _ in sources}) != 1 or any("[" in u.text or u.optional for _, u in sources):
        return []
    volts, source = sources[0]
    evidence, _ = _locate(record, document, source, source.text)
    if evidence is None or not _SYSTEM_VOLTAGE.search(evidence.quote):
        return []
    value.basis.voltage_v = volts
    found = [InheritedBasis(field="voltage_v", evidence=evidence)]
    hertz = {float(m) for m in _HERTZ.findall(evidence.quote)}
    if value.basis.frequency_hz is None and len(hertz) == 1:
        value.basis.frequency_hz = hertz.pop()
        found.append(InheritedBasis(field="frequency_hz", evidence=evidence))
    return found


def _is_current(unit: str | None) -> bool:
    try:
        return bool(unit) and _UNITS.Unit(unit).is_compatible_with("ampere")
    except Exception:  # pint raises many types on text that is not a unit
        return False


def _same_unit(unit: str, quote: str) -> bool:
    """True if a number in the quote has this unit, even spelled differently (A, amperes)."""
    if re.search(r"[0-9][ -]?" + re.escape(unit) + r"(?![A-Za-z])", quote):
        return True
    try:
        wanted = _UNITS.Unit(unit)
    except Exception:  # pint raises many types on text that is not a unit
        return False
    # Only the words right after a number, so "a circuit" is never read as amperes.
    for word in re.findall(r"\d\s*((?:rms |symmetrical )*[A-Za-z]+)", quote):
        try:
            if _UNITS.Unit(word.split()[-1]) == wanted:
                return True
        except Exception:
            continue
    return False


def _checked(r: ExtractedRequirement, quote: str, unit_text: str, open_options: bool):
    """Keep only what the quote states. Return requirement fields and what was removed."""
    problems: list[str] = []
    numbers = [float(n.replace(",", "")) for n in _NUMBER.findall(quote)]

    def stated(value: float | None, name: str, scales: tuple[float, ...] = (1,)) -> float | None:
        if value is None:
            return None
        if any(abs(n * k - value) <= 1e-6 * max(abs(value), 1) for n in numbers for k in scales):
            return value
        problems.append(f"{name} {value:g} is not in the quote and was removed")
        return None

    def words(value: str | None, name: str, text: str = quote) -> str | None:
        if not value or not value.strip():
            return None
        value = flat(value)
        if re.search(rf"(?<!\w){re.escape(value)}(?!\w)", text, re.I):
            return value
        problems.append(f"{name} '{value}' is not in the quote and was removed")
        return None

    current = r.current_type
    if current and not re.search(rf"(?<![a-z])(v?{current})(?![a-z])", quote, re.I):
        current = None  # removed without review: validators fill it from project_defaults
    basis = MeasurementBasis(
        voltage_v=stated(r.voltage_v, "voltage", (1, 1000)) or None,
        duration_s=stated(r.duration_s, "duration", (1, 1 / 1000, 1 / 60, 60)) or None,
        current_type=current,
        # also filled from project_defaults, so removing it needs no review
        frequency_hz=r.frequency_hz if r.frequency_hz in numbers else None,
        test_standard=words(r.test_standard, "test standard"),
        rating_term=words(r.rating_term, "rating name"),
    )
    standards = [s for s in (words(x, "standard") for x in r.standards) if s]
    low, high = stated(r.value_min, "value"), stated(r.value_max, "value")
    if low is not None and high is not None and low > high:
        problems.append("the stated bounds are reversed and were removed")
        low = high = None
    unit, kind, comparator = r.unit, r.kind, r.comparator

    if unit and not _same_unit(unit, quote):
        problems.append(f"unit '{unit}' is not in the quote and was removed")
        unit = None
    rule = None
    if kind is RequirementKind.NUMERIC:
        names = [n for n in (basis.rating_term, r.subject) if n]
        comparator, rule, unsure = limits.decide(quote, names, low, high, comparator)
        if unsure and comparator:
            problems.append(f"confirm the limit is '{comparator.value}'; the spec does not say")
        if comparator is Comparator.MINIMUM and low is None:
            low = high
        if comparator is Comparator.EQUAL:
            low, high = (high if low is None else low), (low if high is None else high)
        if comparator is Comparator.MAXIMUM and high is None:
            high = low
        needed = {
            Comparator.MINIMUM: low is not None,
            Comparator.MAXIMUM: high is not None,
            Comparator.EQUAL: low is not None and high is not None,
            Comparator.RANGE: low is not None and high is not None,
        }
        if not open_options and not needed.get(comparator, False):
            kind = RequirementKind.QUALITATIVE
            problems.append("a number is required but its limit could not be confirmed")
    if kind is not RequirementKind.NUMERIC:
        comparator = rule = None

    value = StatedValue(
        value_text=words(r.value_text, "value text"),
        value_min=low,
        value_max=high,
        unit=unit,
        basis=basis,
        standards=standards,
    )
    fields = {
        "kind": kind,
        "comparator": comparator,
        "tolerance_pct": limits.tolerance_pct(quote) if rule else None,
        "value": None if value == StatedValue() else value,
        "condition": words(r.condition, "condition", unit_text),
    }
    return fields, problems, rule


# ---- run totals --------------------------------------------------------------------------


def _actions(requirements: list[Requirement]) -> list[ActionItem]:
    review = [r for r in requirements if r.needs_human_review]
    if not review:
        return []
    return [
        ActionItem(
            priority=1,
            action=f"Check {len(review)} requirement(s) marked for review",
            reason="Each has a review hint saying what to check and where",
            result_refs=[
                ResultRef(target_type="requirement", target_id=r.requirement_id) for r in review
            ],
        )
    ]


def _total(stats: list[RunStats], seconds: float) -> RunStats:
    costs = [s.cost_usd for s in stats]
    return RunStats(
        models=sorted({m for s in stats for m in s.models}),
        input_tokens=sum(s.input_tokens for s in stats),
        output_tokens=sum(s.output_tokens for s in stats),
        cost_usd=None if None in costs else sum(costs),
        latency_seconds=seconds,
    )
