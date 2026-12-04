"""Adapters for the specialists that are merging in parallel."""

from time import monotonic
from uuid import uuid4

from procurement_core.llm.client import LLMClient
from procurement_core.schemas.bids import (
    AwardRecommendation,
    Bid,
    LeveledComparison,
    LeveledTotal,
)
from procurement_core.schemas.common import (
    ActionItem,
    ErrorCode,
    Failure,
    ResultRef,
    RunStats,
    Warning,
)
from procurement_core.schemas.documents import DocumentRecord, ParsedDocument
from procurement_core.schemas.findings import (
    ComplianceFinding,
    ComplianceReport,
    FindingStatus,
    ValidationOutcome,
    ValidationResult,
)
from procurement_core.schemas.requirements import RequirementSet
from procurement_core.schemas.service import LevelBidsRequest
from procurement_core.specialists.bid_leveling.extract import extract_bid
from procurement_core.specialists.bid_leveling.level import level
from procurement_core.specialists.bid_leveling.recommend import recommend
from procurement_core.specialists.compliance.pipeline import check_compliance

ParsedInput = tuple[DocumentRecord, ParsedDocument]


def run_fields(started: float, stats: list[RunStats]) -> dict:
    costs = [item.cost_usd for item in stats]
    return {
        "run_id": uuid4().hex,
        "trace_id": uuid4().hex,
        "stats": RunStats(
            models=list(dict.fromkeys(model for item in stats for model in item.models)),
            input_tokens=sum(item.input_tokens for item in stats),
            output_tokens=sum(item.output_tokens for item in stats),
            cost_usd=sum(cost for cost in costs if cost is not None)
            if costs and None not in costs
            else None,
            latency_seconds=monotonic() - started,
        ),
    }


def compliance_adapter(
    requirements: RequirementSet, documents: list[ParsedInput], llm: LLMClient
) -> tuple[ComplianceReport, list[Warning]] | Failure:
    started = monotonic()
    try:
        return check_compliance(requirements, documents, llm)
    except NotImplementedError:
        hint = "Compliance is unavailable. Check this requirement against the submitted documents."
    ids = [record.document_id for record, _ in documents]
    findings = [
        ComplianceFinding(
            finding_id=uuid4().hex,
            requirement_id=item.requirement_id,
            requirement_kind=item.kind,
            submittal_document_ids=ids,
            status=FindingStatus.INSUFFICIENT_DATA,
            decided_by="validator",
            spec_evidence=item.evidence,
            validation=ValidationResult(outcome=ValidationOutcome.INSUFFICIENT_DATA, reason=hint),
            confidence=0,
            needs_human_review=True,
            review_hint=hint,
        )
        for item in requirements.requirements
        if item.evidence.verified
    ]
    verified_ids = [finding.finding_id for finding in findings]
    return ComplianceReport(
        **run_fields(started, []),
        spec_document_id=requirements.spec_document_id,
        submittal_document_ids=ids,
        findings=findings,
        actions=[
            ActionItem(
                priority=1,
                action="Review submittals manually",
                reason=hint,
                finding_ids=verified_ids,
            )
        ]
        if verified_ids
        else [],
    ), [Warning(code=ErrorCode.INSUFFICIENT_EVIDENCE, message=hint)]


def bid_adapter(
    request: LevelBidsRequest, documents: list[ParsedInput], llm: LLMClient
) -> tuple[LeveledComparison, list[Warning]] | Failure:
    started = monotonic()
    groups: dict[str, list[ParsedInput]] = {}
    for record, parsed in documents:
        groups.setdefault(record.vendor_id or record.document_id, []).append((record, parsed))
    fields = run_fields(started, [])
    warnings = []
    bids = []
    try:
        for group in groups.values():
            result = extract_bid(group, llm)
            if isinstance(result, Failure):
                return result
            bid, notes = result
            bids.append(bid)
            warnings.extend(notes)
        cells, totals = level(bids, request.scope, request.user_prices)
        recommendation = recommend(bids, cells, totals)
    except NotImplementedError:
        hint = "Bid leveling is unavailable. Compare the submitted bid terms manually."
        warnings.append(Warning(code=ErrorCode.INSUFFICIENT_EVIDENCE, message=hint))
        bids = [
            Bid(
                bid_id=uuid4().hex,
                vendor_id=group[0][0].vendor_id or group[0][0].document_id,
                vendor_name=group[0][0].vendor_id or "Unknown vendor",
                document_ids=[record.document_id for record, _ in group],
                confidence=0,
                needs_human_review=True,
                review_hint=hint,
            )
            for group in groups.values()
        ]
        cells = []
        totals = [LeveledTotal(bid_id=bid.bid_id, complete=False) for bid in bids]
        recommendation = AwardRecommendation(
            reasons=[hint], confidence=0, needs_human_review=True, review_hint=hint
        )
    actions = []
    if recommendation.needs_human_review:
        actions.append(
            ActionItem(
                priority=1,
                action="Review the award recommendation",
                reason=recommendation.review_hint or recommendation.reasons[0],
                result_refs=[ResultRef(target_type="award", target_id=fields["run_id"])],
            )
        )
    fields["stats"].latency_seconds = monotonic() - started
    return LeveledComparison(
        **fields,
        scope=request.scope,
        bids=bids,
        cells=cells,
        totals=totals,
        recommendation=recommendation,
        actions=actions,
    ), warnings
