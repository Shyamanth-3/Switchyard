"""FastAPI routes and local browser UI."""

from contextlib import asynccontextmanager
from pathlib import Path, PureWindowsPath
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from typing import Annotated

from fastapi import Body, FastAPI, File, Form, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from interfaces.mcp_server.server import create_server
from procurement_core.schemas.bids import LeveledComparison
from procurement_core.schemas.common import (
    ErrorCode,
    Failure,
    NonEmptyStr,
    PageNumber,
    StrictModel,
    Success,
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
    ReviewPackageRequest,
)
from procurement_core.service.app_service import SUPPORTED_SUFFIXES, AppService, failure, invalid

STATUS = {
    ErrorCode.INVALID_INPUT: 422,
    ErrorCode.RESOURCE_NOT_FOUND: 404,
    ErrorCode.UNSUPPORTED_FORMAT: 415,
    ErrorCode.LLM_UNAVAILABLE: 503,
    ErrorCode.TIMEOUT: 504,
}


class IngestRequest(StrictModel):
    project_id: NonEmptyStr
    items: list[IngestItem] = Field(min_length=1)


class ComplianceRequest(StrictModel):
    spec_document_id: NonEmptyStr
    submittal_document_ids: list[NonEmptyStr] = Field(min_length=1)


def response(result):
    if isinstance(result, Failure):
        return JSONResponse(
            result.model_dump(mode="json"), status_code=STATUS.get(result.error.code, 422)
        )
    return result


def file_response(result: Success[GeneratedFile] | Failure, *, head: bool = False) -> Response:
    if isinstance(result, Failure):
        return response(result)
    if head:
        return Response(status_code=200, media_type=result.data.media_type)
    return FileResponse(
        result.data.path, filename=result.data.filename, media_type=result.data.media_type
    )


def create_app(service: AppService | None = None) -> FastAPI:
    service = service if service is not None else AppService()
    mcp = create_server(service, allow_paths=False, warmup=False)
    mcp_http = mcp.streamable_http_app(json_response=True)

    @asynccontextmanager
    async def lifespan(_app):
        await run_in_threadpool(service.startup)
        async with mcp_http.router.lifespan_context(mcp_http):
            yield

    static = Path(__file__).with_name("static")
    swagger = static / "swagger"
    local_docs = swagger.is_dir()
    app = FastAPI(
        title="Switchyard",
        lifespan=lifespan,
        docs_url=None if local_docs else "/docs",
        redoc_url=None,
    )
    if local_docs:
        app.mount("/swagger", StaticFiles(directory=swagger), name="swagger")

        @app.get("/docs", include_in_schema=False)
        def docs():
            return get_swagger_ui_html(
                openapi_url="/openapi.json",
                title="Switchyard API",
                swagger_js_url="/swagger/swagger-ui-bundle.js",
                swagger_css_url="/swagger/swagger-ui.css",
                swagger_favicon_url="data:,",
            )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, error):
        messages = [
            ".".join(map(str, issue["loc"])) + ": " + issue["msg"] for issue in error.errors()
        ]
        return response(invalid("; ".join(messages)))

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(static / "index.html")

    @app.post("/projects", responses={422: {"model": Failure}})
    def create_project(
        name: Annotated[NonEmptyStr, Body(embed=True)],
    ) -> Success[Project] | Failure:
        return response(service.create_project(name))

    @app.post("/documents", responses={422: {"model": Failure}})
    def ingest_documents(body: IngestRequest) -> Success[IngestResult] | Failure:
        if any(item.path for item in body.items):
            return response(invalid("Upload files through /documents/upload or supply text"))
        return response(service.ingest_documents(body.project_id, body.items))

    @app.post("/documents/upload", responses={422: {"model": Failure}})
    def upload(
        project_id: Annotated[NonEmptyStr, Form()],
        document_type: Annotated[DocumentType, Form()],
        files: Annotated[list[UploadFile], File()],
        vendor_id: Annotated[str | None, Form()] = None,
        revision_label: Annotated[str | None, Form()] = None,
        supersedes_document_id: Annotated[str | None, Form()] = None,
    ) -> Success[IngestResult] | Failure:
        if supersedes_document_id and len(files) != 1:
            return response(invalid("Upload one document per revision"))
        with TemporaryDirectory() as directory:
            items = []
            for index, file in enumerate(files):
                filename = PureWindowsPath(file.filename or "").name
                if not filename.strip():
                    return response(invalid("Each upload needs a filename"))
                suffix = Path(filename).suffix.lower()
                if suffix not in SUPPORTED_SUFFIXES:
                    return response(
                        failure(
                            ErrorCode.UNSUPPORTED_FORMAT, f"Unsupported extension for {filename}"
                        )
                    )
                path = Path(directory) / f"{index}{suffix}"
                with path.open("wb") as output:
                    copyfileobj(file.file, output)
                items.append(
                    IngestItem(
                        path=str(path),
                        filename=filename,
                        document_type=document_type,
                        vendor_id=vendor_id,
                        revision_label=revision_label,
                        supersedes_document_id=supersedes_document_id,
                    )
                )
            return response(service.ingest_documents(project_id, items))

    @app.get("/documents/{document_id}", responses={404: {"model": Failure}})
    def get_document(document_id: NonEmptyStr) -> Success[DocumentRecord] | Failure:
        return response(service.get_document(document_id))

    @app.post("/requirements/extract", responses={422: {"model": Failure}})
    def requirements(
        spec_document_id: Annotated[NonEmptyStr, Body(embed=True)],
    ) -> Success[RequirementSet] | Failure:
        return response(service.extract_requirements(spec_document_id))

    @app.post("/compliance", responses={422: {"model": Failure}})
    def compliance(body: ComplianceRequest) -> Success[ComplianceReport] | Failure:
        return response(
            service.check_submittal_compliance(body.spec_document_id, body.submittal_document_ids)
        )

    @app.post("/bids/level", responses={422: {"model": Failure}})
    def level(body: LevelBidsRequest) -> Success[LeveledComparison] | Failure:
        return response(service.level_bids(body))

    @app.post("/workflow/review-package", responses={422: {"model": Failure}})
    def review(body: ReviewPackageRequest) -> Success[PackageReview] | Failure:
        return response(service.review_package(body))

    @app.post("/risk", responses={422: {"model": Failure}})
    def risk(
        project_id: Annotated[NonEmptyStr, Body()], items: Annotated[list[RiskInput], Body()]
    ) -> Success[RiskReport] | Failure:
        return response(service.analyze_delivery_risk(project_id, items))

    @app.post("/runs/{run_id}/review-decisions", responses={422: {"model": Failure}})
    def review_decisions(
        run_id: NonEmptyStr, decisions: list[ReviewDecision]
    ) -> Success[PackageReview] | Failure:
        return response(service.submit_review_decisions(run_id, decisions))

    @app.get("/findings/{finding_id}/evidence", responses={404: {"model": Failure}})
    def evidence(finding_id: NonEmptyStr) -> Success[FindingEvidence] | Failure:
        return response(service.get_finding_evidence(finding_id))

    @app.get("/runs/{run_id}/report.xlsx", responses={404: {"model": Failure}})
    def report(run_id: NonEmptyStr) -> Response:
        return file_response(service.get_run_report(run_id))

    @app.head("/runs/{run_id}/report.xlsx", include_in_schema=False)
    def report_exists(run_id: NonEmptyStr) -> Response:
        return file_response(service.get_run_report(run_id), head=True)

    @app.get("/documents/{document_id}/pages/{page}/highlight", responses={404: {"model": Failure}})
    def page_highlight(
        document_id: NonEmptyStr, page: PageNumber, finding_id: str | None = None
    ) -> Response:
        return file_response(service.get_page_highlight(document_id, page, finding_id))

    app.router.routes.extend(mcp_http.routes)
    return app
