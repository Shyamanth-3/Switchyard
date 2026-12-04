"""Check submittals against requirements.

Per requirement: retrieve submittal passages, the LLM proposes a quote and the stated value, code
verifies the quote, a validator decides, and confidence comes from evidence signals.

The judge takes compliance_batch_size requirements per call, each with its own evidence, and
returns one result per requirement ID. Missing, extra or repeated IDs are rejected.
"""

import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from procurement_core.config import get_settings
from procurement_core.evidence import confidence
from procurement_core.evidence.verify import contains, verify_evidence
from procurement_core.ingest.crosscheck import find_conflicts
from procurement_core.ingest.tables import cell_values, full_headers, table_pages
from procurement_core.llm import client as llm_client
from procurement_core.llm.client import LLMClient
from procurement_core.observability.tracing import new_trace_id
from procurement_core.retrieval import concepts
from procurement_core.retrieval.bm25_index import BM25Index, SearchHit
from procurement_core.retrieval.filters import SearchFilter
from procurement_core.schemas.common import (
    ActionItem,
    ConfidenceSignal,
    ErrorCode,
    ErrorDetail,
    Evidence,
    Failure,
    PageRef,
    ParagraphRef,
    RunStats,
    TableRef,
    Warning,
)
from procurement_core.schemas.documents import (
    DocumentRecord,
    DocumentType,
    ParsedDocument,
    ParsedPage,
    ParsedTable,
)
from procurement_core.schemas.findings import (
    LLM_DECIDABLE_KINDS,
    OUTCOME_STATUS,
    ComplianceFinding,
    ComplianceReport,
    ConceptMatch,
    FindingStatus,
    ValidationResult,
)
from procurement_core.schemas.requirements import (
    MeasurementBasis,
    Requirement,
    RequirementKind,
    RequirementSet,
    StatedValue,
)
from procurement_core.validators.numeric import validate_numeric
from procurement_core.validators.standards import validate_standard
from procurement_core.validators.units import to_unit

PROMPT_FILE = Path(llm_client.__file__).parent / "prompts" / "compliance_v1.txt"
STEP = "check_compliance"
TOP_K = 4  # passages retrieved per requirement
WINDOW = 1200  # characters of page text shown around a passage
MAX_OUTPUT_TOKENS = 4096
_NUMBER = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?")
_WITHSTAND = re.compile(r"short[- ]?time|withstand", re.I)
_INTERRUPTING = re.compile(r"interrupt", re.I)
_SHORT_CIRCUIT = re.compile(r"short[- ]?circuit|\bsccr\b|fault current", re.I)

Docs = dict[str, tuple[DocumentRecord, ParsedDocument]]


class Proposal(BaseModel):
    """What the LLM read in a submittal for one requirement. It holds no verdict."""

    found: bool = False
    candidate: str | None = None
    quote: str | None = None
    rating_label: str | None = None
    value_text: str | None = None
    value_min: float | None = None
    value_max: float | None = None
    unit: str | None = None
    voltage_v: float | None = None
    frequency_hz: float | None = None
    duration_s: float | None = None
    current_type: Literal["ac", "dc"] | None = None
    standards: list[str] = Field(default_factory=list)
    feature_stated: bool | None = None


@dataclass(frozen=True)
class Candidate:
    cid: str
    hit: SearchHit
    text: str


@dataclass
class _Run:
    docs: Docs
    paths: dict[str, Path]
    defaults: MeasurementBasis | None
    defaults_source: str | None
    searched: list[PageRef]
    warnings: list[Warning] = field(default_factory=list)


def check_compliance(
    requirements: RequirementSet,
    submittals: list[tuple[DocumentRecord, ParsedDocument]],
    llm: LLMClient,
    *,
    project_defaults: MeasurementBasis | None = None,
    defaults_source: str | None = None,
    paths: dict[str, Path] | None = None,
) -> tuple[ComplianceReport, list[Warning]] | Failure:
    """Retrieve, propose, verify, validate and score each requirement.

    `paths` maps a submittal document_id to its file, for Docling's second opinion on table pages.
    Returns a Failure only when no LLM call succeeded. When some calls fail, their requirements
    get no finding and a warning names them.
    """
    started = time.monotonic()
    run_id, trace_id = uuid.uuid4().hex, new_trace_id()
    if not submittals:
        return _failure(ErrorCode.INVALID_INPUT, "no submittal documents given", trace_id)
    docs: Docs = {r.document_id: (r, d) for r, d in submittals}
    run = _Run(docs, paths or {}, project_defaults, defaults_source, _pages_searched(submittals))
    run.warnings += [
        Warning(
            code=ErrorCode.PAGE_UNREADABLE,
            message=f"{r.filename} page {p.page} could not be read and was not searched",
            document_id=r.document_id,
            page=p.page,
        )
        for r, d in submittals
        for p in d.pages
        if not p.readable
    ]

    index = BM25Index(submittals)
    vendors = {r.vendor_id for r, _ in submittals}
    search = SearchFilter(
        document_ids=frozenset(docs),
        document_type=DocumentType.SUBMITTAL,
        vendor_id=vendors.pop() if len(vendors) == 1 else None,
    )
    candidates = {
        r.requirement_id: _candidates(index, search, r, docs) for r in requirements.requirements
    }
    asked = {
        r.requirement_id: _render(r, candidates[r.requirement_id], docs)
        for r in requirements.requirements
        if candidates[r.requirement_id]
    }
    responses = llm.complete_batches(
        system=PROMPT_FILE.read_text(encoding="utf-8"),
        items=asked,
        schema=Proposal,
        size=get_settings().compliance_batch_size,
        trace_id=trace_id,
        run_id=run_id,
        step=STEP,
        max_tokens=MAX_OUTPUT_TOKENS,
    )
    proposals: dict[str, Proposal] = {}
    failed: list[str] = []
    stats: list[RunStats] = []
    for batch in responses:
        if isinstance(batch.response, Failure):
            failed += batch.ids
            run.warnings.append(
                Warning(
                    code=batch.response.error.code,
                    message=f"Not checked ({batch.response.error.message}); run again later",
                    affected_requirement_ids=batch.ids,
                )
            )
            continue
        stats.append(batch.response.stats)
        for item in batch.response.value.items:
            found = [p for p in item.results if p.found] or item.results or [Proposal()]
            proposals[item.id] = found[0]
    if responses and len(failed) == len(asked):
        return next(b.response for b in responses if isinstance(b.response, Failure))

    findings = [
        _decide(r, proposals.get(r.requirement_id, Proposal()), candidates[r.requirement_id], run)
        for r in requirements.requirements
        if r.requirement_id not in failed
    ]
    for f in findings:
        f.finding_id = f"{run_id[:12]}-{f.requirement_id}"
    report = ComplianceReport(
        run_id=run_id,
        trace_id=trace_id,
        actions=_actions(findings),
        stats=_total(stats, time.monotonic() - started),
        spec_document_id=requirements.spec_document_id,
        submittal_document_ids=list(docs),
        findings=findings,
    )
    return report, run.warnings


def _failure(code: ErrorCode, message: str, trace_id: str) -> Failure:
    return Failure(error=ErrorDetail(code=code, message=message, trace_id=trace_id))


def _pages_searched(submittals) -> list[PageRef]:
    out = []
    for record, doc in submittals:
        if doc.pages:
            out += [
                PageRef(document_id=record.document_id, page=p.page)
                for p in doc.pages
                if p.readable
            ]
        else:
            out.append(PageRef(document_id=record.document_id))
    return out


# ---- retrieval and the LLM request -------------------------------------------------------


def _query(r: Requirement) -> str:
    parts = [r.subject, r.text]
    if r.value:
        parts += [*r.value.standards, r.value.basis.rating_term or ""]
    return " ".join(parts)


def _page(doc: ParsedDocument, number: int | None) -> ParsedPage | None:
    return next((p for p in doc.pages if p.page == number), None)


def _flat(text: str) -> str:
    return " ".join(text.split())


def _window(hit: SearchHit, docs: Docs) -> str:
    """The passage with some page text around it, so a value split across rows stays whole."""
    page = _page(docs[hit.document_id][1], hit.page)
    if page is None:
        return _flat(hit.text)
    text = _flat(page.normalized_text)
    if len(text) <= WINDOW:
        return text
    head = _flat(hit.text)[:40]
    at = text.find(head) if head else -1
    if at < 0:
        return _flat(hit.text)
    start = max(0, at - WINDOW // 3)
    return text[start : start + WINDOW]


def _candidates(index: BM25Index, search: SearchFilter, r: Requirement, docs: Docs):
    out: list[Candidate] = []
    for hit in index.search(_query(r), search, top_k=TOP_K):
        text = _window(hit, docs)
        if all(text != c.text for c in out):
            out.append(Candidate(f"c{len(out) + 1}", hit, text))
    return out


def _describe(r: Requirement) -> str:
    v = r.value
    if v is None:
        return ""
    if v.value_min is not None or v.value_max is not None:
        bounds = sorted({x for x in (v.value_min, v.value_max) if x is not None})
        number = " to ".join(f"{x:g}" for x in bounds)
        return f"{r.comparator.value if r.comparator else ''} {number} {v.unit or ''}".strip()
    return ", ".join(v.standards)


def _render(r: Requirement, candidates: list[Candidate], docs: Docs) -> str:
    lines = [f"REQUIREMENT ({r.kind.value}): {r.subject}", f"Spec text: {r.text}"]
    if value := _describe(r):
        lines.append(f"Spec value: {value}")
    for c in candidates:
        record = docs[c.hit.document_id][0]
        where = f"page {c.hit.page}" if c.hit.page else "no page"
        lines.append(f"\nCANDIDATE {c.cid} ({record.filename}, {where}):\n{c.text}")
    return "\n".join(lines)


# ---- citing --------------------------------------------------------------------------------


def _find_table(doc: ParsedDocument, table_id: str) -> ParsedTable | None:
    tables = doc.tables + [t for p in doc.pages for t in p.tables]
    return next((t for t in tables if t.table_id == table_id), None)


def _row_ref(doc: ParsedDocument, table: ParsedTable, row: int, page: int | None) -> TableRef:
    cols = sorted({c.col for c in table.cells if c.row == row and c.text.strip()})
    headers = [h for col in cols for h in full_headers(doc, table, col)]
    pages = table_pages(doc, table) or ([page] if page else [])
    return TableRef(
        table_id=table.table_id,
        row=row,
        sheet=table.sheet,
        column_headers=list(dict.fromkeys(headers)),
        pages=pages,
    )


def _in_table(
    record: DocumentRecord, doc: ParsedDocument, quote: str, tables, page: int | None
) -> Evidence | None:
    """Verified evidence for the table row that holds the whole quote, if there is one."""
    for table in tables:
        for row in sorted({c.row for c in table.cells}):
            evidence = Evidence(
                document_id=record.document_id,
                page=page,
                table_ref=_row_ref(doc, table, row, page),
                quote=quote,
            )
            evidence = verify_evidence(evidence, doc)
            if evidence.verified:
                return evidence
    return None


def _at(record: DocumentRecord, doc: ParsedDocument, quote: str, hit: SearchHit | None):
    """Verified evidence at the hit's page or own locator; with no hit, at any page."""
    if hit is not None and hit.page is None:
        evidence = Evidence(
            document_id=record.document_id,
            paragraph_ref=hit.paragraph_ref,
            table_ref=hit.table_ref,
            section_path=hit.section_path,
            quote=quote,
        )
        evidence = verify_evidence(evidence, doc)
        return evidence if evidence.verified else None
    for page in doc.pages if hit is None else [_page(doc, hit.page)]:
        if page is None:
            continue
        evidence = verify_evidence(
            Evidence(document_id=record.document_id, page=page.page, quote=quote), doc
        )
        if evidence.verified:
            return _in_table(record, doc, quote, page.tables, page.page) or evidence
    return None


def _anywhere(record: DocumentRecord, doc: ParsedDocument, quote: str) -> Evidence | None:
    """Search a whole document: every page, then page-less paragraphs and tables."""
    if found := _at(record, doc, quote, None):
        return found
    for block in doc.blocks:
        if block.paragraph_index is None:
            continue
        ref = ParagraphRef(
            section_number=block.section_number, paragraph_index=block.paragraph_index
        )
        evidence = Evidence(document_id=record.document_id, paragraph_ref=ref, quote=quote)
        evidence = verify_evidence(evidence, doc)
        if evidence.verified:
            return evidence
    return _in_table(record, doc, quote, doc.tables, None)


def _cite(p: Proposal, candidates: list[Candidate], docs: Docs) -> tuple[Evidence | None, bool]:
    """Return verified evidence and whether it was found away from the cited candidate.

    The quote is checked where the LLM said, then in the other candidates, then in every page of
    every submittal. A quote found nowhere is dropped.
    """
    quote = (p.quote or "").strip().strip("\"'“”")
    if not quote:
        return None, False
    quotes = list(dict.fromkeys([quote, quote.rstrip(".;,")]))
    chosen = [c for c in candidates if c.cid == p.candidate]
    others = [c for c in candidates if c.cid != p.candidate]
    for text in quotes:
        for n, c in enumerate([*chosen, *others]):
            record, doc = docs[c.hit.document_id]
            if evidence := _at(record, doc, text, c.hit):
                return evidence, n >= len(chosen)
    for text in quotes:
        for record, doc in docs.values():
            if evidence := _anywhere(record, doc, text):
                return evidence, True
    return None, False


# ---- deciding ------------------------------------------------------------------------------


def quantity_type(r: Requirement) -> str:
    """The validator's quantity type, from the requirement's own words and unit."""
    v = r.value
    unit = v.unit if v else None
    current = bool(unit) and to_unit(StatedValue(value_min=1, unit=unit), "A") is not None
    words = " ".join([(v.basis.rating_term or "") if v else "", r.subject, r.text])
    if not current:
        return "basis_independent"
    if (v and v.basis.duration_s) or _WITHSTAND.search(words):
        return "short_time_withstand"
    if _INTERRUPTING.search(words):
        return "interrupting_current"
    if _SHORT_CIRCUIT.search(words):
        return "short_circuit_current"
    return "continuous_current"


def _in_quote(value: float | None, quote: str, scales=(1,)) -> float | None:
    """Keep a number only if the quote states it (in any of the given scales)."""
    if value is None:
        return None
    numbers = [float(n.replace(",", "")) for n in _NUMBER.findall(quote)]
    ok = any(abs(n * k - value) <= 1e-6 * max(abs(value), 1) for n in numbers for k in scales)
    return value if ok else None


def _words_in_quote(text: str | None, quote: str) -> str | None:
    if not text or not text.strip():
        return None
    return text.strip() if contains(quote, text.strip()) else None


def _provided(p: Proposal, quote: str) -> StatedValue:
    """The submitted value, keeping only what the quote states. The validator rechecks numbers."""
    current = p.current_type
    if current and not re.search(rf"(?<![a-z])v?{current}(?![a-z])", quote, re.I):
        current = None
    # Code also reads them from the verified quote when it states exactly one.
    stated = {m.lower() for m in re.findall(r"(?<![A-Za-z])V?(AC|DC)(?![A-Za-z])", quote)}
    if current is None and len(stated) == 1:
        current = stated.pop()
    hertz = {float(h) for h in re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)\s*Hz\b", quote)}
    frequency = _in_quote(p.frequency_hz, quote)
    if frequency is None and len(hertz) == 1:
        frequency = hertz.pop()
    return StatedValue(
        value_text=_words_in_quote(p.value_text, quote),
        value_min=p.value_min,
        value_max=p.value_max,
        unit=p.unit,
        basis=MeasurementBasis(
            voltage_v=_in_quote(p.voltage_v, quote, (1, 1000)),
            duration_s=_in_quote(p.duration_s, quote, (1, 1 / 1000, 1 / 60, 60)),
            frequency_hz=frequency,
            current_type=current,
        ),
        standards=[s for s in (_words_in_quote(x, quote) for x in p.standards) if s],
    )


def _validate_numeric(r: Requirement, p: Proposal, evidence: Evidence, run: _Run):
    """Run the numeric validator. The rating name is compared only as a withstand class guard.

    A short-time withstand is a different quantity from an instantaneous rating. If the two sides
    fall in different classes the validator sees two different rating names (not_comparable).
    Otherwise the names are left out: the LLM chose the row and the validator decides on value,
    unit, voltage and duration.
    """
    kind = quantity_type(r)
    provided = _provided(p, evidence.quote)
    label = _words_in_quote(p.rating_label, evidence.quote)
    required = r.model_copy(deep=True)
    spec_withstand = kind == "short_time_withstand"
    offer_withstand = bool(
        _WITHSTAND.search(label or evidence.quote) or provided.basis.duration_s is not None
    )
    if required.value is not None:
        if spec_withstand != offer_withstand:
            name = "short-time withstand" if spec_withstand else required.subject
            required.value.basis.rating_term = name
            provided.basis.rating_term = label or "a rating of another class"
        else:
            required.value.basis.rating_term = None
    return validate_numeric(
        required,
        provided,
        quantity_type=kind,
        provided_evidence=evidence,
        project_defaults=run.defaults,
    )


def _basis_source(r: Requirement, run: _Run) -> str:
    if quantity_type(r) == "basis_independent" or r.value is None:
        return "n/a"
    if r.value.basis.voltage_v is not None:
        inherited = any(i.field == "voltage_v" for i in r.inherited_basis)
        return "inherited" if inherited else "stated"
    return "default" if run.defaults and run.defaults.voltage_v else "unstated"


def _concept_match(r: Requirement, quote: str) -> ConceptMatch | None:
    """A curated `equivalent` term pair whose two names appear in the spec text and the quote."""
    for c in concepts.load():
        if c.relation != "equivalent":
            continue
        for a, b in ((c.term, c.related_term), (c.related_term, c.term)):
            if contains(r.text, a) and contains(quote, b):
                return ConceptMatch(required_term=a, found_term=b, source=c.source)
    return None


def _where(evidence: Evidence, docs: Docs) -> str:
    name = docs[evidence.document_id][0].filename
    if evidence.page:
        return f"{name} page {evidence.page}"
    if evidence.table_ref:
        return f"{name} table {evidence.table_ref.table_id} row {evidence.table_ref.row}"
    return f"{name} paragraph {evidence.paragraph_ref.paragraph_index}"


def _table_checks(evidence: Evidence, run: _Run) -> tuple[list[str], float]:
    """Review reasons from table evidence and how far the two parsers agree (1 = agree)."""
    ref = evidence.table_ref
    if ref is None:
        return [], 1.0
    record, doc = run.docs[evidence.document_id]
    reasons = []
    table = _find_table(doc, ref.table_id)
    if table is not None and ref.row is not None:
        cols = sorted({c.col for c in table.cells if c.row == ref.row and c.text.strip()})
        refs = [v[1] for col in cols for v in cell_values(doc, table, ref.row, col)]
        if any("|" in h for r in [ref, *refs] for h in r.column_headers):
            reasons.append(
                "the cell holds several values whose conditions could not be matched "
                "one to one; read the column headers on the page"
            )
    path = run.paths.get(record.document_id)
    page = _page(doc, evidence.page)
    if path is None or page is None or Path(path).suffix.lower() != ".pdf":
        return reasons, 0.7
    try:
        from procurement_core.ingest.docling_parser import second_opinion

        second = second_opinion(Path(path), page.page)
    except Exception as error:  # a failed second opinion must not fail the finding
        reasons.append(f"the second parser could not read the page ({type(error).__name__})")
        return reasons, 0.5
    conflicts = find_conflicts(evidence, page, second)
    run.warnings += conflicts
    if conflicts:
        reasons.append("two parsers read this table differently (TABLE_EXTRACTION_CONFLICT)")
        return reasons, 0.0
    return reasons, 1.0


def _decide(r: Requirement, p: Proposal, candidates: list[Candidate], run: _Run):
    evidence, snapped = _cite(p, candidates, run.docs) if p.found else (None, False)
    reasons: list[str] = []
    validation: ValidationResult | None = None
    match: ConceptMatch | None = None
    decided_by = "validator"
    agree = 1.0

    if evidence is None:
        searched = ", ".join(
            f"{run.docs[s.document_id][0].filename} p{s.page}" if s.page else s.document_id
            for s in run.searched
        )
        if p.found:
            status = FindingStatus.INSUFFICIENT_DATA
            reasons.append(
                f"a statement was proposed but its quote is not in the submittal and was "
                f"dropped; search {searched} for '{r.subject}'"
            )
        else:
            status = FindingStatus.MISSING
            reasons.append(
                f"no statement of '{r.subject}' was found in {searched}; confirm it is not in "
                f"another document, or ask the vendor"
            )
    else:
        table_reasons, agree = _table_checks(evidence, run)
        reasons += table_reasons
        if evidence.used_ocr:
            reasons.append("the submittal page was read by OCR")
        if snapped:
            reasons.append("the quote was found away from the passage the model cited")
        if r.kind is RequirementKind.NUMERIC:
            validation = _validate_numeric(r, p, evidence, run)
        elif r.kind is RequirementKind.STANDARD:
            validation = validate_standard(r, _provided(p, evidence.quote))
        elif r.kind is RequirementKind.COMMERCIAL:
            validation = ValidationResult(
                outcome="insufficient_data",
                reason="No validator decides a commercial term in a submittal; compare by hand.",
                required=r.text,
                provided=evidence.quote,
            )
        if validation is not None:
            status = OUTCOME_STATUS[validation.outcome]
            if status in confidence.ALWAYS_REVIEW:
                reasons.append(validation.reason)
        elif r.kind in LLM_DECIDABLE_KINDS and p.feature_stated is not None:
            decided_by = "llm_verified_quote"
            status = FindingStatus.COMPLIES if p.feature_stated else FindingStatus.DEVIATES
            match = _concept_match(r, evidence.quote) if p.feature_stated else None
            if match is None:
                state = "provides" if p.feature_stated else "does not provide"
                reasons.append(
                    f"the model read that the submittal {state} it; confirm the quote meets "
                    f"'{r.text[:160]}'"
                )
        else:
            status = FindingStatus.INSUFFICIENT_DATA
            reasons.append("the quote does not say whether it is provided")

    if r.unresolved_options:
        reasons.append("the spec still has an open bracketed choice: " + r.unresolved_options[0])
    if r.evidence.used_ocr or any(i.evidence.used_ocr for i in r.inherited_basis):
        reasons.append("the spec text was read by OCR")
    basis = _basis_source(r, run)
    score = confidence.score(_signals(evidence, snapped, status, decided_by, match, basis, agree))
    review = bool(reasons) or confidence.needs_review(score, status)
    if review and not reasons:
        reasons.append(f"confidence {score.score:.2f} is below the review threshold")
    where = _where(evidence, run.docs) if evidence else "the submittal"
    spec_where = f"spec page {r.evidence.page}" if r.evidence.page else "the spec"
    if basis == "default":
        reasons.append(f"the spec voltage basis is the project default from {run.defaults_source}")
    hint = f"{r.requirement_id} ({spec_where}) vs {where}: " + "; ".join(reasons)
    return ComplianceFinding(
        finding_id="pending",
        requirement_id=r.requirement_id,
        requirement_kind=r.kind,
        submittal_document_ids=list(run.docs),
        status=status,
        decided_by=decided_by,
        spec_evidence=r.evidence,
        submittal_evidence=[evidence] if evidence else [],
        pages_searched=run.searched if status is FindingStatus.MISSING else [],
        validation=validation,
        concept_match=match,
        confidence=score.score,
        needs_human_review=review,
        review_hint=hint[:1000] if review else None,
    )


def _signals(evidence, snapped, status, decided_by, match, basis, agree) -> list[ConfidenceSignal]:
    s = confidence.signal
    if evidence is None:
        quote = s(
            "submittal_quote",
            0.5 if status is FindingStatus.MISSING else 0.0,
            0.25,
            "no submittal quote: absence cannot be quoted, or the proposed quote was dropped",
        )
    else:
        quote = s(
            "submittal_quote",
            0.7 if snapped else 1.0,
            0.25,
            "submittal quote verified where cited; 0.7 if found elsewhere",
        )
    if decided_by == "llm_verified_quote":
        decision = s(
            "decision",
            0.9 if match else 0.5,
            0.25,
            "decided from a verified quote; 0.9 with a curated equivalent term",
        )
    elif status is FindingStatus.MISSING:
        decision = s("decision", 0.6, 0.25, "missing: nothing found in the pages searched")
    elif status is FindingStatus.INSUFFICIENT_DATA:
        decision = s("decision", 0.4, 0.25, "the validator could not decide")
    else:
        decision = s("decision", 1.0, 0.25, "a validator reached a deterministic result")
    basis_value = {"n/a": 1.0, "stated": 1.0, "inherited": 0.9, "default": 0.7, "unstated": 0.5}
    ocr = evidence is not None and evidence.used_ocr
    return [
        s("spec_quote", 1.0, 0.15, "spec quote verified in the spec text"),
        quote,
        decision,
        s(
            "basis",
            basis_value[basis],
            0.1,
            "measurement basis stated 1, inherited 0.9, project default 0.7, unstated 0.5",
        ),
        s("parsing", 0.3 if ocr else 1.0, 0.15, "page text read directly, not by OCR"),
        s(
            "parsers_agree",
            agree,
            0.1,
            "table read the same by PyMuPDF and Docling; 0.7 if not checked, 0 if they conflict",
        ),
    ]


# ---- run totals ----------------------------------------------------------------------------


def _actions(findings: list[ComplianceFinding]) -> list[ActionItem]:
    groups = [
        (
            FindingStatus.DEVIATES,
            "Request a resubmittal for the deviating items",
            "The submittal states values or features that do not meet the spec",
        ),
        (
            FindingStatus.MISSING,
            "Ask the vendor for the missing items",
            "Nothing in the submittal addresses these requirements",
        ),
    ]
    out = []
    for status, action, reason in groups:
        ids = [f.finding_id for f in findings if f.status is status]
        if ids:
            out.append(
                ActionItem(priority=len(out) + 1, action=action, reason=reason, finding_ids=ids)
            )
    review = [f.finding_id for f in findings if f.needs_human_review]
    if review:
        out.append(
            ActionItem(
                priority=len(out) + 1,
                action=f"Check {len(review)} finding(s) marked for review",
                reason="Each has a review hint saying what to check and where",
                finding_ids=review,
            )
        )
    return out


def _total(stats: list[RunStats], seconds: float) -> RunStats:
    costs = [s.cost_usd for s in stats]
    return RunStats(
        models=sorted({m for s in stats for m in s.models}),
        input_tokens=sum(s.input_tokens for s in stats),
        output_tokens=sum(s.output_tokens for s in stats),
        cost_usd=None if None in costs else sum(costs),
        latency_seconds=seconds,
    )
