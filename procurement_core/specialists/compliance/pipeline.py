"""Check submittals against requirements.

The judge takes compliance_batch_size requirements per call, each with its own evidence, and
returns one result per requirement ID. Missing, extra or repeated IDs are rejected.
"""

from procurement_core.llm.client import LLMClient
from procurement_core.schemas.common import Warning
from procurement_core.schemas.documents import DocumentRecord, ParsedDocument
from procurement_core.schemas.findings import ComplianceReport
from procurement_core.schemas.requirements import RequirementSet


def check_compliance(
    requirements: RequirementSet,
    submittals: list[tuple[DocumentRecord, ParsedDocument]],
    llm: LLMClient,
) -> tuple[ComplianceReport, list[Warning]]:
    """Retrieve, propose, verify, validate and score each requirement."""
    raise NotImplementedError
