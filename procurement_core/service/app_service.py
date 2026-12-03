"""The only API that interfaces and the workflow call.

Every method returns Success or Failure and never raises for a bad request. Methods are
synchronous; FastAPI and MCP should run them in a worker thread.
"""

from procurement_core.schemas.bids import LeveledComparison
from procurement_core.schemas.common import Failure, Success
from procurement_core.schemas.documents import DocumentRecord, IngestItem, IngestResult, Project
from procurement_core.schemas.findings import ComplianceReport, FindingEvidence, ReviewDecision
from procurement_core.schemas.requirements import RequirementSet
from procurement_core.schemas.risk import RiskInput, RiskReport
from procurement_core.schemas.service import (
    GeneratedFile,
    LevelBidsRequest,
    PackageReview,
    ReviewPackageRequest,
)


class AppService:
    def create_project(self, name: str) -> Success[Project] | Failure:
        """Create a project."""
        raise NotImplementedError

    def ingest_documents(
        self, project_id: str, items: list[IngestItem]
    ) -> Success[IngestResult] | Failure:
        """Register and parse files or text. Reuses the parse cache."""
        raise NotImplementedError

    def get_document(self, document_id: str) -> Success[DocumentRecord] | Failure:
        """Return one document record."""
        raise NotImplementedError

    def extract_requirements(self, spec_document_id: str) -> Success[RequirementSet] | Failure:
        """Extract a spec's atomic requirements."""
        raise NotImplementedError

    def check_submittal_compliance(
        self, spec_document_id: str, submittal_document_ids: list[str]
    ) -> Success[ComplianceReport] | Failure:
        """Check one vendor's submittals. Deviations are a success."""
        raise NotImplementedError

    def level_bids(self, request: LevelBidsRequest) -> Success[LeveledComparison] | Failure:
        """Compare bids on a common scope."""
        raise NotImplementedError

    def analyze_delivery_risk(
        self, project_id: str, items: list[RiskInput]
    ) -> Success[RiskReport] | Failure:
        """Forecast arrival against need-by dates (conditional)."""
        raise NotImplementedError

    def get_finding_evidence(self, finding_id: str) -> Success[FindingEvidence] | Failure:
        """Return a saved finding and whether it is still current."""
        raise NotImplementedError

    def review_package(self, request: ReviewPackageRequest) -> Success[PackageReview] | Failure:
        """Run the full chain. May stop with human reviews pending."""
        raise NotImplementedError

    def submit_review_decisions(
        self, run_id: str, decisions: list[ReviewDecision]
    ) -> Success[PackageReview] | Failure:
        """Save human decisions and resume the run."""
        raise NotImplementedError

    def get_run_report(self, run_id: str) -> Success[GeneratedFile] | Failure:
        """Return the Excel report for a saved run."""
        raise NotImplementedError

    def get_page_highlight(
        self, document_id: str, page: int, finding_id: str | None = None
    ) -> Success[GeneratedFile] | Failure:
        """Return a page image, with a finding's evidence highlighted if given."""
        raise NotImplementedError
