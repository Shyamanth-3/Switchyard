"""Check submittals against the spec's own list."""

from procurement_core.schemas.documents import DocumentRecord, ParsedDocument
from procurement_core.schemas.findings import ComplianceFinding
from procurement_core.schemas.requirements import RequirementSet


def check_completeness(
    requirements: RequirementSet,
    submittals: list[tuple[DocumentRecord, ParsedDocument]],
) -> list[ComplianceFinding]:
    """Return one finding per required document."""
    raise NotImplementedError
