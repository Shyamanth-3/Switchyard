"""Draft clarification emails, from templates. Never sent."""

from procurement_core.schemas.bids import Bid
from procurement_core.schemas.common import Evidence
from procurement_core.schemas.findings import ComplianceReport, FindingStatus
from procurement_core.schemas.service import DraftEmail

BODY = "Hello,\n\nPlease respond to the following clarification requests.\n\n{}\n\nThank you."


def _quote(evidence: Evidence) -> str:
    location = [evidence.document_id]
    if evidence.page is not None:
        location.append(f"page {evidence.page}")
    if evidence.table_ref:
        table = evidence.table_ref
        if evidence.page is None and table.pages:
            location.append("pages " + ", ".join(map(str, table.pages)))
        location.append(f"table {table.table_id}")
    if evidence.paragraph_ref:
        paragraph = evidence.paragraph_ref
        location.append(f"paragraph index {paragraph.paragraph_index}")
    return f'"{evidence.quote}" ({", ".join(location)})'


def draft_deviation_email(vendor_id: str, report: ComplianceReport) -> DraftEmail | None:
    """Draft questions about deviations, or None if there are none."""
    sections = []
    evidence = []
    for finding in report.findings:
        if finding.status is not FindingStatus.DEVIATES:
            continue
        quotes = [finding.spec_evidence, *finding.submittal_evidence]
        evidence.extend(quotes)
        submittal_quotes = "\n".join(_quote(source) for source in finding.submittal_evidence)
        sections.append(
            f"Requirement {finding.requirement_id} (finding {finding.finding_id})\n"
            f"Specification\n{_quote(finding.spec_evidence)}\n"
            f"Submittal\n{submittal_quotes}\n"
            "Please explain the difference and provide a revised submittal or supporting evidence."
        )
    if not sections:
        return None
    return DraftEmail(
        vendor_id=vendor_id,
        subject="DRAFT - Submittal clarification",
        body=BODY.format("\n\n".join(sections)),
        evidence=evidence,
    )


def draft_exclusion_email(bid: Bid) -> DraftEmail | None:
    """Draft questions about exclusions, or None if there are none."""
    sections = []
    evidence = []
    for exclusion in bid.exclusions:
        quotes = [source for source in exclusion.evidence if source.verified]
        if not quotes:
            continue
        evidence.extend(quotes)
        cited_text = "\n".join(_quote(source) for source in quotes)
        sections.append(
            f"Bid {bid.bid_id}\n{cited_text}\n"
            "Please confirm the excluded scope and let us know whether you can include it. "
            "If so, please provide any price and delivery impact."
        )
    if not sections:
        return None
    return DraftEmail(
        vendor_id=bid.vendor_id,
        subject="DRAFT - Bid exclusion clarification",
        body=BODY.format("\n\n".join(sections)),
        evidence=evidence,
    )
