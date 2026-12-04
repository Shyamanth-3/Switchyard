from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from interfaces.api.main import create_app
from procurement_core.ingest import cache
from procurement_core.schemas.common import ErrorCode, Evidence, ParagraphRef, RunStats, Warning
from procurement_core.schemas.documents import DocumentType, IngestItem
from procurement_core.schemas.requirements import Requirement, RequirementKind, RequirementSet
from procurement_core.service import adapters, app_service
from procurement_core.service.app_service import AppService


def incomplete(*_args, **_kwargs):
    raise NotImplementedError


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(
        cache, "get_settings", lambda: SimpleNamespace(cache_dir=tmp_path / "cache")
    )
    monkeypatch.setattr(app_service, "load_models", lambda: None)
    for name in ("check_compliance", "level_bids"):
        monkeypatch.setattr(adapters, name, incomplete)
    return AppService(runs_dir=tmp_path / "runs", files_dir=tmp_path / "files")


def register(service, kind, **fields):
    item = IngestItem(text="document text", document_type=kind, **fields)
    return service.ingest_documents("project", [item]).data.documents[0]


def test_parser_warning_document_ids_and_failed_batch(service, monkeypatch, tmp_path):
    parse = app_service.parse_document

    def parse_with_warning(path, kind):
        parsed, warnings, hit = parse(path, kind)
        return (
            parsed,
            [
                *warnings,
                Warning(code=ErrorCode.PAGE_UNREADABLE, message="Unreadable page", page=1),
            ],
            hit,
        )

    monkeypatch.setattr(app_service, "parse_document", parse_with_warning)
    item = IngestItem(text="same text", document_type=DocumentType.SPEC)
    batch = service.ingest_documents("project", [item, item])
    one, two = [item.document_id for item in batch.data.documents]
    assert [warning.document_id for warning in batch.warnings] == [one, two]
    assert batch.data.cached_document_ids == [two]
    originals = set((service.files / "originals").iterdir())
    unsupported = IngestItem(path=str(tmp_path / "unsupported.bin"), document_type="bid")
    result = service.ingest_documents("project", [item, unsupported])
    assert result.error.code == ErrorCode.UNSUPPORTED_FORMAT
    assert set((service.files / "originals").iterdir()) == originals
    assert len(service._documents()) == 2


def extract(record, parsed, _llm):
    evidence = Evidence(
        document_id=record.document_id,
        paragraph_ref=ParagraphRef(paragraph_index=0),
        quote=parsed.blocks[0].text,
        verified=True,
    )
    return RequirementSet(
        run_id="requirements",
        trace_id="trace",
        stats=RunStats(latency_seconds=0),
        spec_document_id=record.document_id,
        requirements=[
            Requirement(
                requirement_id="2.2",
                spec_document_id=record.document_id,
                kind=RequirementKind.FEATURE,
                subject="Test requirement",
                text=evidence.quote,
                confidence=1,
                needs_human_review=False,
                evidence=evidence,
            )
        ],
    ), []


def test_package_upload_review_report_and_revision(service, monkeypatch):
    monkeypatch.setattr(app_service, "extract_requirements", extract)
    with TestClient(create_app(service)) as client:
        assert client.get("/docs").status_code == 200
        assert "What to do now" in client.get("/").text
        project_id = client.post("/projects", json={"name": "Test"}).json()["data"]["project_id"]

        def upload(kind, filename, vendor=None, replaces=None):
            data = {"project_id": project_id, "document_type": kind}
            if vendor:
                data["vendor_id"] = vendor
            if replaces:
                data["supersedes_document_id"] = replaces
            result = client.post(
                "/documents/upload", data=data, files={"files": (filename, b"Uploaded text")}
            )
            assert result.status_code == 200, result.text
            return result.json()["data"]["documents"][0]

        spec = upload("spec", "spec.txt")
        submittal = upload("submittal", "submittal.txt", "offer")
        bid = upload("bid", "bid.txt")
        request = {
            "project_id": project_id,
            "spec_document_id": spec["document_id"],
            "bid_document_ids": [bid["document_id"]],
            "submittals": [{"vendor_id": "offer", "document_ids": [submittal["document_id"]]}],
        }
        response = client.post("/workflow/review-package", json=request)
        assert response.status_code == 200, response.text
        value = response.json()["data"]
        assert value["status"] == "pending_review"
        assert value["comparison"]["recommendation"]["recommended_bid_id"] is None
        assert value["comparison"]["scope"][0]["requirement_ids"] == ["2.2"]
        assert (service.runs.directory / (value["run_id"] + ".json")).is_file()
        report = value["compliance"][0]
        finding = report["findings"][0]
        assert finding["status"] == "insufficient_data"
        assert finding["spec_evidence"]["quote"] == "Uploaded text"

        decisions = [
            {
                **{key: target[key] for key in ("target_type", "target_id")},
                "run_id": value["run_id"],
                "decision": "approve",
                "reviewer": "Test",
                "decided_at": datetime.now(UTC).isoformat(),
            }
            for target in value["pending_reviews"]
        ]
        review_url = f"/runs/{value['run_id']}/review-decisions"
        assert client.post(review_url, json=decisions).json()["data"]["status"] == "complete"
        assert client.post(review_url, json=decisions).status_code == 422

        report_url = f"/runs/{report['run_id']}/report.xlsx"
        monkeypatch.setattr(app_service.excel, "write_compliance_matrix", incomplete)
        assert client.head(report_url).status_code == 404
        monkeypatch.setattr(
            app_service.excel, "write_compliance_matrix", lambda _, path: path.write_bytes(b"excel")
        )
        assert client.head(report_url).status_code == 200
        assert client.get(report_url).content == b"excel"

        path = f"/findings/{finding['finding_id']}/evidence"
        assert client.get(path).json()["data"]["is_current"]
        revision = upload("submittal", "revision.txt", "offer", submittal["document_id"])
        assert revision["version"] == 2
        assert not client.get(path).json()["data"]["is_current"]
        assert (
            not AppService(runs_dir=service.runs.directory, files_dir=service.files)
            .get_finding_evidence(finding["finding_id"])
            .data.is_current
        )


def test_request_and_llm_failures(service, monkeypatch):
    spec = register(service, DocumentType.SPEC)
    llm_error = app_service.failure(ErrorCode.LLM_UNAVAILABLE, "Provider unavailable")
    monkeypatch.setattr(app_service, "extract_requirements", lambda *_args: llm_error)
    with TestClient(create_app(service)) as client:
        response = client.post("/requirements/extract", json={"spec_document_id": spec.document_id})
        assert response.status_code == 503
        assert response.json() == llm_error.model_dump(mode="json")
        response = client.post("/compliance", json={})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "INVALID_INPUT"
        response = client.get("/runs/invalid..path/report.xlsx")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
