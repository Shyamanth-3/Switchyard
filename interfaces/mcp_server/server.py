"""Switchyard MCP entry point for stdio and Streamable HTTP."""

import argparse
from contextlib import asynccontextmanager

from anyio import create_task_group
from anyio.to_thread import run_sync
from mcp.server.mcpserver import MCPServer

from procurement_core.service.app_service import AppService

from .tools import register_tools


def create_server(
    service: AppService, *, allow_paths: bool = True, warmup: bool = True
) -> MCPServer:
    @asynccontextmanager
    async def lifespan(_server):
        if not warmup:
            yield None
            return
        # Clients can negotiate and discover tools while Docling loads local weights.
        async with create_task_group() as tasks:
            tasks.start_soon(run_sync, service.startup)
            yield None

    server = MCPServer("Switchyard", lifespan=lifespan)
    register_tools(server, service, allow_paths=allow_paths)
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Switchyard MCP server")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    stdio = args.transport == "stdio"
    server = create_server(AppService(), allow_paths=stdio)
    if stdio:
        server.run()
    else:
        server.run(transport="streamable-http", port=args.port, json_response=True)


if __name__ == "__main__":
    main()
