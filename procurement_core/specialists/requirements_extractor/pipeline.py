"""Spec to atomic requirements."""

from procurement_core.llm.client import LLMClient
from procurement_core.schemas.common import Warning
from procurement_core.schemas.documents import DocumentRecord, ParsedDocument
from procurement_core.schemas.requirements import RequirementSet


def extract_requirements(
    record: DocumentRecord, document: ParsedDocument, llm: LLMClient
) -> tuple[RequirementSet, list[Warning]]:
    """Extract cited requirements from Part 2 and the submittals list."""
    raise NotImplementedError
