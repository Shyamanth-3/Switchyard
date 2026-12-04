from threading import Event

from anyio import fail_after, run
from fastapi.testclient import TestClient
from mcp import Client

from interfaces.api.main import create_app
from interfaces.mcp_server.server import create_server
from procurement_core.ingest import cache
from procurement_core.service import app_service
from procurement_core.service.app_service import AppService


def test_mcp_tool_discovery_during_model_warmup(tmp_path, monkeypatch):
    entered, release = Event(), Event()
    service = AppService(runs_dir=tmp_path / "runs", files_dir=tmp_path / "files")

    def startup():
        entered.set()
        assert release.wait(10)

    monkeypatch.setattr(service, "startup", startup)

    async def discover():
        with fail_after(5):
            async with Client(create_server(service)) as client:
                try:
                    assert len((await client.list_tools()).tools) == 6
                finally:
                    release.set()
        assert entered.is_set()

    run(discover)


def test_http_mcp_tools_and_envelopes(monkeypatch, tmp_path):
    monkeypatch.setattr(app_service, "load_models", lambda: None)
    monkeypatch.setattr(cache.get_settings(), "cache_dir", tmp_path / "cache")
    service = AppService(runs_dir=tmp_path / "runs", files_dir=tmp_path / "files")
    with TestClient(create_app(service), base_url="http://localhost:8000") as client:
        headers = {"Accept": "application/json, text/event-stream"}

        def request(method, params, request_id):
            rpc = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
            response = client.post("/mcp", json=rpc, headers=headers)
            assert response.status_code == 200, response.text
            return response

        initialized = request(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "switchyard-test", "version": "1"},
            },
            1,
        )
        headers["Mcp-Session-Id"] = initialized.headers["Mcp-Session-Id"]
        headers["MCP-Protocol-Version"] = initialized.json()["result"]["protocolVersion"]
        notification = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        assert client.post("/mcp", json=notification, headers=headers).status_code == 202
        tools = request("tools/list", {}, 2).json()["result"]["tools"]
        assert {tool["name"] for tool in tools} == {
            "ingest_documents",
            "extract_requirements",
            "check_submittal_compliance",
            "level_bids",
            "get_finding_evidence",
            "review_package",
        }
        assert all(tool.get("outputSchema") for tool in tools)

        def ingest(arguments, request_id):
            return request(
                "tools/call",
                {
                    "name": "ingest_documents",
                    "arguments": {"project_id": "test", "items": [arguments]},
                },
                request_id,
            ).json()["result"]

        success = ingest({"text": "Test document", "document_type": "spec"}, 3)
        assert not success.get("isError", False)
        assert success["structuredContent"]["success"]
        error = ingest({"path": "source.pdf", "document_type": "spec"}, 4)
        assert error["isError"]
        assert error["structuredContent"]["error"]["code"] == "INVALID_INPUT"
