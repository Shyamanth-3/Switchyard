"""MCP server (SDK v2)."""

from mcp.server.mcpserver import MCPServer

from procurement_core.service.app_service import AppService


def create_server(service: AppService) -> MCPServer:
    """Build the server and register its tools."""
    raise NotImplementedError


def main() -> None:
    """Run over stdio."""
    raise NotImplementedError


if __name__ == "__main__":
    main()
