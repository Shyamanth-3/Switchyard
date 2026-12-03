"""Reads and writes for business records."""

from sqlalchemy import Engine

from procurement_core.schemas.common import RunResult
from procurement_core.schemas.documents import DocumentRecord, Project
from procurement_core.schemas.findings import ComplianceFinding, ReviewDecision


class Repository:
    def __init__(self, engine: Engine) -> None:
        raise NotImplementedError

    def save_project(self, project: Project) -> None:
        """Save a project."""
        raise NotImplementedError

    def get_project(self, project_id: str) -> Project | None:
        """Return a project, or None."""
        raise NotImplementedError

    def save_document(self, document: DocumentRecord) -> None:
        """Save a document record."""
        raise NotImplementedError

    def get_document(self, document_id: str) -> DocumentRecord | None:
        """Return a document record, or None."""
        raise NotImplementedError

    def get_superseded_by(self, document_id: str) -> str | None:
        """Compute the newer revision's ID from supersedes_document_id."""
        raise NotImplementedError

    def is_current(self, document_id: str) -> bool:
        """Compute whether no newer revision exists."""
        raise NotImplementedError

    def save_run(self, project_id: str, result: RunResult) -> None:
        """Save any specialist result, including its findings or bids."""
        raise NotImplementedError

    def get_run(self, run_id: str) -> RunResult | None:
        """Return a result as its original type, or None."""
        raise NotImplementedError

    def get_finding(self, finding_id: str) -> ComplianceFinding | None:
        """Return a finding, or None."""
        raise NotImplementedError

    def save_review_decisions(self, decisions: list[ReviewDecision]) -> None:
        """Save human decisions."""
        raise NotImplementedError
