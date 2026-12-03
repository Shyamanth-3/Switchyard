"""MCP tools: validate input, call AppService, return the envelope."""

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult

from procurement_core.schemas.common import Failure, Success
from procurement_core.service.app_service import AppService


def to_tool_result(result: Success | Failure) -> CallToolResult:
    """Return the envelope as structured content. Only Failure sets is_error."""
    raise NotImplementedError


def register_tools(server: MCPServer, service: AppService) -> None:
    """Register the seven tools in ARCHITECTURE.md section 12."""
    raise NotImplementedError
