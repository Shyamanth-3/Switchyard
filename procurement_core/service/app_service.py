"""Shared procurement operations for MCP, FastAPI and the package workflow."""

import json
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from shutil import copyfile
from threading import RLock
from time import monotonic
from typing import TypeVar
from uuid import uuid4

from procurement_core.config import get_settings
from procurement_core.ingest import cache
from procurement_core.ingest.docling_parser import load_models
from procurement_core.ingest.router import FLOW, TABULAR, TEXT, IngestError, parse_document
from procurement_core.llm.client import LLMClient
from procurement_core.reports import excel, highlight
from procurement_core.schemas.bids import LeveledComparison, ScopeItem
from procurement_core.schemas.common import (
    ErrorCode,
    ErrorDetail,
    Failure,
    RunResult,
    StrictModel,
    Success,
    Warning,
)
from procurement_core.schemas.documents import (
    DocumentRecord,
    DocumentType,
    IngestItem,
    IngestResult,
    Project,
)
from procurement_core.schemas.findings import ComplianceReport, FindingEvidence, ReviewDecision
from procurement_core.schemas.requirements import RequirementSet
from procurement_core.schemas.risk import RiskInput, RiskReport
from procurement_core.schemas.service import (
    GeneratedFile,
    LevelBidsRequest,
    PackageReview,
    PendingReview,
    ReviewPackageRequest,
)
from procurement_core.specialists.requirements_extractor.pipeline import extract_requirements
from procurement_core.storage.run_store import RunStore, json_path, write_json

from .adapters import ParsedInput, bid_adapter, compliance_adapter, run_fields

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SUPPORTED_SUFFIXES = frozenset(FLOW | TABULAR | TEXT | {".pdf"})
T = TypeVar("T", bound=RunResult)


def failure(code: ErrorCode, message: str) -> Failure:
    return Failure(error=ErrorDetail(code=code, message=message, trace_id=uuid4().hex))


def invalid(message: str) -> Failure:
    return failure(ErrorCode.INVALID_INPUT, message)


def missing(message: str) -> Failure:
    return failure(ErrorCode.RESOURCE_NOT_FOUND, message)


def common_scope(checklist: list[ScopeItem], requirements: RequirementSet) -> list[ScopeItem]:
    covered = {key for item in checklist for key in [item.scope_item_id, *item.requirement_ids]}
    return [
        *checklist,
        *(
            ScopeItem(
                scope_item_id=item.requirement_id,
                description=item.text,
                requirement_ids=[item.requirement_id],
            )
            for item in requirements.requirements
            if item.requirement_id not in covered
            and not item.unresolved_options
            and item.evidence.verified
        ),
    ]


class StoredDocument(StrictModel):
    record: DocumentRecord
    suffix: str
    config_hash: str


class DocumentBatch(StrictModel):
    documents: list[StoredDocument]


class ReviewLog(StrictModel):
    decisions: list[ReviewDecision]


class AppService:
    def __init__(
        self,
        *,
        runs_dir: Path = Path("data/runs"),
        files_dir: Path | None = None,
        llm: LLMClient | None = None,
    ) -> None:
        self.runs = RunStore(runs_dir)
        self.files = files_dir if files_dir is not None else get_settings().files_dir
        self.llm = llm if llm is not None else LLMClient()
        self._lock = RLock()

    def startup(self) -> None:
        load_models()

    def create_project(self, name: str) -> Success[Project] | Failure:
        if not name.strip():
            return invalid("Project name is required")
        return Success(
            data=Project(project_id=uuid4().hex, name=name.strip(), created_at=datetime.now(UTC))
        )

    def _documents(self) -> dict[str, StoredDocument]:
        return {
            doc.record.document_id: doc
            for path in (self.files / "index").glob("*.json")
            for doc in DocumentBatch.model_validate_json(path.read_bytes()).documents
        }

    def _original(self, document: StoredDocument) -> Path:
        return self.files / "originals" / (document.record.document_id + document.suffix)

    def ingest_documents(
        self, project_id: str, items: list[IngestItem]
    ) -> Success[IngestResult] | Failure:
        """Register files under a project ID supplied by either client or create_project."""
        if not project_id.strip() or not items:
            return invalid("A project ID and at least one document are required")
        warnings, cached, documents = [], [], []
        with self._lock:
            registered = self._documents()
            replaced = {doc.record.supersedes_document_id for doc in registered.values()}
            originals = []
            published = False
            try:
                for item in items:
                    prior = None
                    if item.supersedes_document_id:
                        entry = registered.get(item.supersedes_document_id)
                        if entry is None:
                            return missing("The document to supersede was not found")
                        prior = entry.record
                        if (
                            prior.project_id != project_id
                            or prior.vendor_id != item.vendor_id
                            or prior.document_type != item.document_type
                            or prior.document_id in replaced
                        ):
                            return invalid(
                                "A revision must replace a current document "
                                "of the same project, vendor and type"
                            )
                        replaced.add(prior.document_id)
                    source = Path(item.path) if item.path else None
                    filename = PureWindowsPath(
                        item.filename or (source.name if source else "pasted.txt")
                    ).name
                    if not filename.strip():
                        return invalid("Document filename is required")
                    suffix = source.suffix.lower() if source else ".txt"
                    if suffix not in SUPPORTED_SUFFIXES:
                        return failure(
                            ErrorCode.UNSUPPORTED_FORMAT, "Unsupported document extension"
                        )
                    document_id = uuid4().hex
                    destination = self.files / "originals" / (document_id + suffix)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    originals.append(destination)
                    if source is not None:
                        try:
                            copyfile(source, destination)
                        except (OSError, ValueError):
                            return missing(f"Cannot open {filename}")
                    else:
                        destination.write_bytes((item.text or "").encode("utf-8"))
                    parsed, notes, hit = parse_document(destination, item.document_type)
                    record = DocumentRecord(
                        document_id=document_id,
                        project_id=project_id,
                        vendor_id=item.vendor_id,
                        document_type=item.document_type,
                        sha256=parsed.sha256,
                        filename=filename,
                        version=prior.version + 1 if prior else 1,
                        revision_label=item.revision_label,
                        supersedes_document_id=item.supersedes_document_id,
                        page_count=len(parsed.pages),
                        parser_version=parsed.parser_version,
                        ingested_at=datetime.now(UTC),
                    )
                    documents.append(
                        StoredDocument(
                            record=record, suffix=suffix, config_hash=parsed.parser_config_hash
                        )
                    )
                    for note in notes:
                        details = note.details
                        if note.code == ErrorCode.TABLE_EXTRACTION_CONFLICT:
                            details = {**details, "document_id": document_id}
                        warnings.append(
                            note.model_copy(
                                update={
                                    "document_id": document_id,
                                    "details": details,
                                }
                            )
                        )
                    if hit:
                        cached.append(document_id)
                write_json(
                    self.files / "index" / f"{uuid4().hex}.json", DocumentBatch(documents=documents)
                )
                published = True
            except IngestError as error:
                return failure(error.code, str(error).replace(destination.name, filename, 1))
            finally:
                if not published:
                    for original in originals:
                        original.unlink(missing_ok=True)
        return Success(
            data=IngestResult(
                documents=[item.record for item in documents], cached_document_ids=cached
            ),
            warnings=warnings,
        )

    def get_document(self, document_id: str) -> Success[DocumentRecord] | Failure:
        document = self._documents().get(document_id)
        return Success(data=document.record) if document else missing("Document was not found")

    def _resolve(
        self, ids: list[str], kind: DocumentType, *, project_id: str | None = None
    ) -> list[ParsedInput] | Failure:
        if not ids or len(set(ids)) != len(ids):
            return invalid("Provide at least one document ID and avoid duplicate IDs")
        registered = self._documents()
        result = []
        for document_id in ids:
            item = registered.get(document_id)
            if item is None:
                return missing(f"Document {document_id} was not found")
            record = item.record
            if record.document_type != kind or (project_id and record.project_id != project_id):
                return invalid(
                    f"Document {document_id} must be a {kind.value} in the requested project"
                )
            try:
                parsed = cache.load(record.sha256, record.parser_version, item.config_hash)
                if parsed is None:
                    parsed, _, _ = parse_document(self._original(item), kind)
            except IngestError as error:
                return failure(
                    error.code, str(error).replace(self._original(item).name, record.filename, 1)
                )
            result.append((record, parsed))
        return result

    def _save_result(self, result: tuple[T, list[Warning]] | Failure) -> Success[T] | Failure:
        if isinstance(result, Failure):
            return result
        data, warnings = result
        self.runs.save(data, data.run_id)
        return Success(data=data, warnings=warnings)

    def _extract(self, spec: ParsedInput) -> Success[RequirementSet] | Failure:
        return self._save_result(extract_requirements(*spec, self.llm))

    def extract_requirements(self, spec_document_id: str) -> Success[RequirementSet] | Failure:
        resolved = self._resolve([spec_document_id], DocumentType.SPEC)
        return resolved if isinstance(resolved, Failure) else self._extract(resolved[0])

    def _compliance(
        self, requirements: RequirementSet, submittals: list[ParsedInput]
    ) -> Success[ComplianceReport] | Failure:
        return self._save_result(compliance_adapter(requirements, submittals, self.llm))

    def check_submittal_compliance(
        self, spec_document_id: str, submittal_document_ids: list[str]
    ) -> Success[ComplianceReport] | Failure:
        spec = self._resolve([spec_document_id], DocumentType.SPEC)
        if isinstance(spec, Failure):
            return spec
        submittals = self._resolve(
            submittal_document_ids, DocumentType.SUBMITTAL, project_id=spec[0][0].project_id
        )
        if isinstance(submittals, Failure):
            return submittals
        vendors = {record.vendor_id for record, _ in submittals if record.vendor_id}
        if len(vendors) > 1:
            return invalid("Check one vendor's submittals at a time")
        requirements = self._extract(spec[0])
        if isinstance(requirements, Failure):
            return requirements
        result = self._compliance(requirements.data, submittals)
        if isinstance(result, Success):
            result.warnings[:0] = requirements.warnings
        return result

    def level_bids(self, request: LevelBidsRequest) -> Success[LeveledComparison] | Failure:
        bids = self._resolve(
            request.bid_document_ids, DocumentType.BID, project_id=request.project_id
        )
        if isinstance(bids, Failure):
            return bids
        warnings = []
        if request.spec_document_id:
            spec = self._resolve(
                [request.spec_document_id], DocumentType.SPEC, project_id=request.project_id
            )
            if isinstance(spec, Failure):
                return spec
            requirements = self._extract(spec[0])
            if isinstance(requirements, Failure):
                return requirements
            request = request.model_copy(
                update={
                    "scope": common_scope(request.scope, requirements.data),
                }
            )
            warnings = requirements.warnings
        result = self._save_result(bid_adapter(request, bids, self.llm))
        if isinstance(result, Success):
            result.warnings[:0] = warnings
        return result

    def analyze_delivery_risk(
        self, project_id: str, items: list[RiskInput]
    ) -> Success[RiskReport] | Failure:
        return invalid("Delivery risk is disabled for this release")

    def get_finding_evidence(self, finding_id: str) -> Success[FindingEvidence] | Failure:
        for raw in self.runs.records():
            run = json.loads(raw)
            for value in run.get("findings", []):
                if value["finding_id"] == finding_id:
                    documents = self._documents()
                    superseded = {doc.record.supersedes_document_id for doc in documents.values()}
                    ids = [value["spec_evidence"]["document_id"], *value["submittal_document_ids"]]
                    return Success(
                        data=FindingEvidence(
                            finding=value, is_current=not superseded.intersection(ids)
                        )
                    )
        return missing("Finding was not found")

    def review_package(self, request: ReviewPackageRequest) -> Success[PackageReview] | Failure:
        return review_package(self, request)

    def submit_review_decisions(
        self, run_id: str, decisions: list[ReviewDecision]
    ) -> Success[PackageReview] | Failure:
        with self._lock:
            raw = self.runs.read(run_id)
            if raw is None or "pending_reviews" not in json.loads(raw):
                return missing("Package run was not found")
            package = PackageReview.model_validate_json(raw)
            log_path = json_path(self.runs.directory / "reviews", run_id)
            assert log_path is not None
            log = (
                ReviewLog.model_validate_json(log_path.read_bytes())
                if log_path.is_file()
                else ReviewLog(decisions=[])
            )
            pending = {(item.target_type, item.target_id) for item in package.pending_reviews}
            reviewed = {(item.target_type, item.target_id) for item in log.decisions}
            targets = {(item.target_type, item.target_id) for item in decisions}
            if (
                not decisions
                or len(targets) != len(decisions)
                or any(item.run_id != run_id for item in decisions)
                or not targets <= pending - reviewed
            ):
                return invalid("Each decision must address a distinct pending target in this run")
            log.decisions.extend(decisions)
            write_json(log_path, log)
            remainder = [
                item
                for item in package.pending_reviews
                if (item.target_type, item.target_id) not in reviewed | targets
            ]
            return Success(
                data=package.model_copy(
                    update={
                        "pending_reviews": remainder,
                        "status": "pending_review" if remainder else "complete",
                    }
                )
            )

    def get_run_report(self, run_id: str) -> Success[GeneratedFile] | Failure:
        raw = self.runs.read(run_id)
        if raw is None:
            return missing("Run was not found")
        path = self.runs.directory / f"{run_id}.xlsx"
        with self._lock:
            if not path.is_file():
                run = json.loads(raw)
                temp = self.runs.directory / f"{uuid4().hex}.xlsx"
                try:
                    if "findings" in run:
                        excel.write_compliance_matrix(ComplianceReport.model_validate(run), temp)
                    elif "recommendation" in run:
                        excel.write_leveling_sheet(LeveledComparison.model_validate(run), temp)
                    else:
                        return missing("No Excel report is available for this run")
                    temp.replace(path)
                except NotImplementedError:
                    return missing("No Excel report is available for this run")
                finally:
                    temp.unlink(missing_ok=True)
        return Success(data=GeneratedFile(path=str(path), filename=path.name, media_type=XLSX))

    def get_page_highlight(
        self, document_id: str, page: int, finding_id: str | None = None
    ) -> Success[GeneratedFile] | Failure:
        document = self._documents().get(document_id)
        if (
            document is None
            or document.suffix != ".pdf"
            or not 1 <= page <= document.record.page_count
        ):
            return missing("PDF page was not found")
        evidence = []
        if finding_id:
            result = self.get_finding_evidence(finding_id)
            if isinstance(result, Failure):
                return result
            finding = result.data.finding
            evidence = [
                item
                for item in [finding.spec_evidence, *finding.submittal_evidence]
                if item.document_id == document_id and item.page == page
            ]
        path = self.files / "pages" / f"{document_id}-{page}-{uuid4().hex}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            highlight.render_highlight(self._original(document), page, evidence, path)
        except NotImplementedError:
            return missing("Page previews are unavailable")
        return Success(
            data=GeneratedFile(path=str(path), filename=path.name, media_type="image/png")
        )


def review_package(
    service: AppService, request: ReviewPackageRequest
) -> Success[PackageReview] | Failure:
    """Resolve ingested inputs and run each specialist once in dependency order."""
    started = monotonic()
    spec = service._resolve(
        [request.spec_document_id], DocumentType.SPEC, project_id=request.project_id
    )
    if isinstance(spec, Failure):
        return spec
    bids = service._resolve(
        request.bid_document_ids, DocumentType.BID, project_id=request.project_id
    )
    if isinstance(bids, Failure):
        return bids
    batches = []
    seen_vendors = set()
    for group in request.submittals:
        if group.vendor_id in seen_vendors:
            return invalid("Group each vendor's submittals in one entry")
        seen_vendors.add(group.vendor_id)
        batch = service._resolve(
            group.document_ids, DocumentType.SUBMITTAL, project_id=request.project_id
        )
        if isinstance(batch, Failure):
            return batch
        if any(record.vendor_id not in (None, group.vendor_id) for record, _ in batch):
            return invalid("The submittal vendor differs from its registered vendor")
        batches.append(batch)

    requirements = service._extract(spec[0])
    if isinstance(requirements, Failure):
        return requirements
    warnings = list(requirements.warnings)
    reports = []
    for batch in batches:
        result = service._compliance(requirements.data, batch)
        if isinstance(result, Failure):
            return result
        reports.append(result.data)
        warnings.extend(result.warnings)

    comparison_result = service._save_result(
        bid_adapter(
            LevelBidsRequest(
                project_id=request.project_id,
                spec_document_id=request.spec_document_id,
                bid_document_ids=request.bid_document_ids,
                scope=common_scope(request.scope, requirements.data),
                user_prices=request.user_prices,
            ),
            bids,
            service.llm,
        )
    )
    if isinstance(comparison_result, Failure):
        return comparison_result
    comparison = comparison_result.data
    warnings.extend(comparison_result.warnings)
    targets = (
        [("requirement", item.requirement_id, item) for item in requirements.data.requirements]
        + [("finding", item.finding_id, item) for report in reports for item in report.findings]
        + [("bid", item.bid_id, item) for item in comparison.bids]
        + [("award", comparison.run_id, comparison.recommendation)]
    )
    pending = [
        PendingReview(target_type=kind, target_id=key, review_hint=item.review_hint)
        for kind, key, item in targets
        if item.needs_human_review
    ]
    results = [requirements.data, *reports, comparison]
    package = PackageReview(
        **run_fields(started, [item.stats for item in results]),
        status="pending_review" if pending else "complete",
        requirements=requirements.data,
        compliance=reports,
        comparison=comparison,
        pending_reviews=pending,
        actions=sorted(
            [action for item in results for action in item.actions],
            key=lambda action: action.priority,
        ),
    )
    service.runs.save(package, package.run_id)
    return Success(data=package, warnings=warnings)
