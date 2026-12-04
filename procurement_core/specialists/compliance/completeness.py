"""Check submittals against the spec's own list of required documents (e.g. section 1.4)."""

from procurement_core.llm.client import LLMClient
from procurement_core.schemas.common import Failure, Warning
from procurement_core.schemas.documents import DocumentRecord, ParsedDocument
from procurement_core.schemas.findings import ComplianceFinding
from procurement_core.schemas.requirements import RequirementKind, RequirementSet
from procurement_core.specialists.compliance.pipeline import check_compliance


def check_completeness(
    requirements: RequirementSet,
    submittals: list[tuple[DocumentRecord, ParsedDocument]],
    llm: LLMClient,
) -> tuple[list[ComplianceFinding], list[Warning]] | Failure:
    """Return one finding per required document: complies with a quote, or missing with the
    pages searched. Every page of every submitted document is searched."""
    documents = [r for r in requirements.requirements if r.kind is RequirementKind.DOCUMENT]
    if not documents:
        return [], []
    result = check_compliance(
        requirements.model_copy(update={"requirements": documents}), submittals, llm
    )
    if isinstance(result, Failure):
        return result
    report, warnings = result
    return report.findings, warnings
