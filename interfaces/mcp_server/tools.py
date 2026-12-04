"""MCP tools: validate input, call AppService, return the envelope."""

from typing import Annotated, Generic, TypeVar

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent
from pydantic import ConfigDict, Field, RootModel

from procurement_core.schemas.bids import LeveledComparison
from procurement_core.schemas.common import Failure, NonEmptyStr, Success
from procurement_core.schemas.documents import IngestItem, IngestResult
from procurement_core.schemas.findings import ComplianceReport, FindingEvidence
from procurement_core.schemas.requirements import RequirementSet
from procurement_core.schemas.service import LevelBidsRequest, PackageReview, ReviewPackageRequest
from procurement_core.service.app_service import AppService, invalid

T = TypeVar("T")


class ToolEnvelope(
    RootModel[Annotated[Success[T] | Failure, Field(discriminator="success")]], Generic[T]
):
    """Give MCP an object schema without the SDK's default union result wrapper."""

    model_config = ConfigDict(json_schema_extra={"type": "object"})


def to_tool_result(result: Success | Failure) -> CallToolResult:
    """Return both structured content and a JSON fallback for older clients."""
    return CallToolResult(
        content=[TextContent(type="text", text=result.model_dump_json())],
        structured_content=result.model_dump(mode="json"),
        is_error=isinstance(result, Failure),
    )


def register_tools(server: MCPServer, service: AppService, *, allow_paths: bool) -> None:
    @server.tool()
    def ingest_documents(
        project_id: NonEmptyStr, items: Annotated[list[IngestItem], Field(min_length=1)]
    ) -> Annotated[CallToolResult, ToolEnvelope[IngestResult]]:
        """Register documents under a project ID. Paths are available over local stdio."""
        if not allow_paths and any(item.path for item in items):
            return to_tool_result(invalid("Upload files through /documents/upload or supply text"))
        return to_tool_result(service.ingest_documents(project_id, items))

    @server.tool()
    def extract_requirements(
        spec_document_id: NonEmptyStr,
    ) -> Annotated[CallToolResult, ToolEnvelope[RequirementSet]]:
        """Extract atomic requirements from an ingested spec."""
        return to_tool_result(service.extract_requirements(spec_document_id))

    @server.tool()
    def check_submittal_compliance(
        spec_document_id: NonEmptyStr,
        submittal_document_ids: Annotated[list[NonEmptyStr], Field(min_length=1)],
    ) -> Annotated[CallToolResult, ToolEnvelope[ComplianceReport]]:
        """Check one vendor's submittals against the spec. Deviations are successful findings."""
        return to_tool_result(
            service.check_submittal_compliance(spec_document_id, submittal_document_ids)
        )

    @server.tool()
    def level_bids(
        request: LevelBidsRequest,
    ) -> Annotated[CallToolResult, ToolEnvelope[LeveledComparison]]:
        """Compare registered bids on a common scope with optional user-supplied gap prices."""
        return to_tool_result(service.level_bids(request))

    @server.tool()
    def get_finding_evidence(
        finding_id: NonEmptyStr,
    ) -> Annotated[CallToolResult, ToolEnvelope[FindingEvidence]]:
        """Read a saved finding, its verified quotes and whether its documents are current."""
        return to_tool_result(service.get_finding_evidence(finding_id))

    @server.tool()
    def review_package(
        request: ReviewPackageRequest,
    ) -> Annotated[CallToolResult, ToolEnvelope[PackageReview]]:
        """Run requirements, compliance and bid leveling on ingested document IDs."""
        return to_tool_result(service.review_package(request))
