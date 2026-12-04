"""'What to do now' summary."""

from procurement_core.schemas.bids import LeveledComparison
from procurement_core.schemas.common import ActionItem, ResultRef
from procurement_core.schemas.findings import ComplianceReport, FindingStatus

FINDING_ACTIONS = {
    FindingStatus.DEVIATES: (1, "Request a corrected submittal"),
    FindingStatus.MISSING: (2, "Request supporting documentation"),
    FindingStatus.NOT_COMPARABLE: (3, "Request comparable evidence"),
    FindingStatus.INSUFFICIENT_DATA: (3, "Request additional evidence"),
}


def summarize(result: ComplianceReport | LeveledComparison) -> list[ActionItem]:
    """Return actions, most important first."""
    if isinstance(result, LeveledComparison):
        recommendation = result.recommendation
        bid_id = recommendation.recommended_bid_id
        refs = [ResultRef(target_type="award", target_id=result.run_id)]
        if bid_id:
            refs.append(ResultRef(target_type="bid", target_id=bid_id))
        if bid_id is None:
            action = "Resolve the open issues before selecting a bid"
        elif recommendation.needs_human_review:
            action = f"Resolve the review items for recommended bid {bid_id} before award"
        else:
            action = f"Review recommended bid {bid_id} for award approval"
        reason = "\n".join(recommendation.reasons)
        if recommendation.needs_human_review and recommendation.review_hint:
            reason = f"{recommendation.review_hint}\n{reason}"
        return [ActionItem(priority=1, action=action, reason=reason, result_refs=refs)]

    actions = []
    for finding in result.findings:
        if finding.needs_human_review:
            priority, action = 1, "Review the finding"
        elif finding.status in FINDING_ACTIONS:
            priority, action = FINDING_ACTIONS[finding.status]
        else:
            continue
        reason = finding.review_hint if finding.needs_human_review else None
        if not reason:
            reason = finding.validation.reason if finding.validation else str(finding.status)
        actions.append(
            ActionItem(
                priority=priority,
                action=f"{action} for requirement {finding.requirement_id}",
                reason=reason,
                finding_ids=[finding.finding_id],
            )
        )
    return sorted(actions, key=lambda action: (action.priority, action.finding_ids[0]))
