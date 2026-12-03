"""Regression checks for generation, labels, provenance and metrics."""

import json
import zipfile
from pathlib import Path

import pymupdf
import pytest

from evals.citations import collect_evidence, verifies
from evals.generators.artifacts import readback, write_pdf, write_xlsx
from evals.generators.spec import build_spec
from evals.models import GeneratorParameters, GroundTruth, Prediction
from evals.run_eval import evaluate, score, unique_map
from evals.stubs import run_specialists
from procurement_core.schemas.common import Evidence, Failure, Success

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / "evals/dev"


def cases():
    manifest = json.loads((DEV / "manifest.json").read_text(encoding="utf-8"))
    return [DEV / name for name in manifest["cases"]]


@pytest.mark.parametrize("path", cases(), ids=lambda p: p.parent.name)
def test_generated_case_schema_and_all_citations(path):
    truth = GroundTruth.model_validate_json(path.read_text(encoding="utf-8"))
    reference = {did: readback(ROOT / name) for did, name in truth.input.files.items()}
    assert len(truth.compliance.findings) == 8
    assert len(truth.comparison.cells) == 6
    assert truth.seeds
    for doc in truth.input.documents:
        assert doc.sha256 == reference[doc.document_id].sha256
    for evidence in collect_evidence(truth):
        assert verifies(evidence, reference)
    for finding in truth.compliance.findings:
        if finding.status != "complies":
            assert any(
                finding.requirement_id in seed.target_ids and seed.expected == finding.status
                for seed in truth.seeds
            )
    synthetic = next(r for r in truth.requirements.requirements if r.requirement_id == "2.2.1-g")
    assert "SYNTHETIC" in synthetic.text
    assert truth.synthetic_requirement_ids == ["2.2.1-g"]


def test_expected_issue_outcomes_and_missing_attachment():
    expected = {
        "02-wrong-rating": ("2.2.1-c", "deviates"),
        "03-voltage-basis": ("2.2.1-c", "not_comparable"),
        "04-duration-basis": ("2.2.1-g", "not_comparable"),
        "05-missing-feature": ("2.2.6-a", "missing"),
        "07-kaic": ("2.2.3-a", "deviates"),
        "08-amperes": ("2.2.3-a", "deviates"),
        "09-range-fail": ("2.2.1-c", "deviates"),
        "10-range-pass": ("2.2.1-c", "complies"),
        "14-missing-document": ("1.4-sd06-switchgear-design-tests", "missing"),
        "15-basis-unstated": ("2.2.1-c", "insufficient_data"),
        "17-range-crossing": ("2.2.1-c", "insufficient_data"),
    }
    for case, (rid, status) in expected.items():
        truth = GroundTruth.model_validate_json((DEV / case / "ground_truth.json").read_text())
        finding = next(f for f in truth.compliance.findings if f.requirement_id == rid)
        assert finding.status == status
        if status == "missing":
            assert finding.pages_searched and not finding.submittal_evidence
    omitted = GroundTruth.model_validate_json(
        (DEV / "14-missing-document/ground_truth.json").read_text()
    )
    assert "design-tests" not in omitted.input.files
    assert not (DEV / "14-missing-document/design_tests.pdf").exists()


def test_scope_gaps_alternates_and_footnotes():
    for case, status in [
        ("06-footnote", "excluded"),
        ("12-omitted-scope", "not_mentioned"),
        ("13-alternate", "priced_separately"),
    ]:
        truth = GroundTruth.model_validate_json((DEV / case / "ground_truth.json").read_text())
        cells = [c for c in truth.comparison.cells if c.scope_item_id == "remote-racking"]
        assert {c.status for c in cells} == {status}
        if status == "priced_separately":
            assert truth.comparison.totals[0].total.amount == 105000
            assert truth.comparison.bids[0].base_price.price.amount == 100000
        else:
            assert all(t.total is None and not t.complete for t in truth.comparison.totals)
        if status == "not_mentioned":
            assert all(not c.evidence for c in cells)
        if status == "excluded":
            assert all("Footnote 1" in c.evidence[0].quote for c in cells)


def test_resolved_full_spec_and_split_table():
    text = (ROOT / "data/demo_project/project_alpha_spec.txt").read_text()
    assert all(token not in text for token in ["[", "]", "_____", "NOTE:"])
    assert all(token in text for token in ["PART 1", "PART 2", "PART 3", "60 Hz", "Modbus TCP"])
    assert "Modbus RTU" not in text
    assert "Ground fault protection: residual type sensing on the main breaker" in text
    assert "suitable for use as service equipment" in text
    with pymupdf.open(DEV / "11-split-table/submittal.pdf") as pdf:
        assert len(pdf) == 2
        assert "Assembly SCCR" in pdf[0].get_text()
        assert "Table 1 continued" in pdf[1].get_text()
        assert "Short-time withstand" in pdf[1].get_text()


def test_citation_forgery_at_page_cell_and_combined_locators():
    truth = GroundTruth.model_validate_json((cases()[0]).read_text())
    reference = truth.citation_reference
    real = truth.compliance.findings[0].submittal_evidence[0]
    assert verifies(real, reference)
    assert not verifies(real.model_copy(update={"quote": "Invented quotation"}), reference)
    assert not verifies(real.model_copy(update={"page": 999}), reference)
    cell = next(c for c in truth.comparison.cells if c.bid_id == "bid-b").evidence[0]
    bad_ref = cell.table_ref.model_copy(update={"row": 999})
    assert not verifies(cell.model_copy(update={"table_ref": bad_ref}), reference)
    combined = Evidence(
        document_id=real.document_id,
        quote=real.quote,
        page=real.page,
        table_ref={"table_id": "nonexistent"},
        verified=True,
    )
    assert not verifies(combined, reference)


def test_metrics_wrong_unknown_and_absent_predictions():
    result = score(
        {"a": "complies", "b": "deviates", "c": "missing"},
        {"a": "deviates", "b": "deviates", "fake": "complies"},
        ["complies", "deviates", "missing"],
        set(),
    )
    assert result["per_status"]["deviates"]["precision"] == 0.5
    assert result["per_status"]["deviates"]["recall"] == 1
    assert result["per_status"]["missing"]["fn"] == 1
    assert result["accuracy_on_answered_items"] == 1 / 3
    assert result["coverage"] == 2 / 3
    with pytest.raises(ValueError, match="Duplicate"):
        unique_map([1, 1], lambda x: x, lambda x: x)


def test_stub_metrics_and_oracle_wiring_only():
    paths = cases()
    assert len(paths) >= 12
    metrics = evaluate(paths, run_specialists)
    assert metrics["compliance"]["coverage"] == 0
    assert metrics["compliance"]["accuracy_on_answered_items"] is None
    assert metrics["invented_citation_rate"] is None
    assert metrics["llm_requests_used"] == 0
    truths = {p.parent.name: GroundTruth.model_validate_json(p.read_text()) for p in paths}

    def oracle(request):
        truth = truths[request.case_id]
        return Success(
            data=Prediction(findings=truth.compliance.findings, cells=truth.comparison.cells)
        )

    oracle_metrics = evaluate(paths, oracle)
    assert oracle_metrics["compliance"]["accuracy_on_answered_items"] == 1
    assert oracle_metrics["bid_scope"]["coverage"] == 1
    assert oracle_metrics["invented_citation_rate"] == 0


def test_reproducible_artifacts(tmp_path):
    for suffix, writer in [
        (".pdf", lambda p: write_pdf(p, [["Synthetic text"]])),
        (".xlsx", lambda p: write_xlsx(p, ["Synthetic text"])),
    ]:
        path = tmp_path / ("stable" + suffix)
        writer(path)
        first = path.read_bytes()
        writer(path)
        assert path.read_bytes() == first
        if suffix == ".xlsx":
            with zipfile.ZipFile(path) as archive:
                core = archive.read("docProps/core.xml")
                assert core.count(b"2026-12-03T00:00:00Z") == 2


def test_invented_rate_checks_supplied_quote_and_failure_accounting():
    path = cases()[0]
    truth = GroundTruth.model_validate_json(path.read_text())
    finding = truth.compliance.findings[0].model_copy(deep=True)
    finding.submittal_evidence[0].quote = "Fabricated but marked verified"

    def forged(_request):
        return Success(data=Prediction(findings=[finding], llm_requests=3))

    result = evaluate([path], forged)
    assert result["invented_citation_rate"] == 0.5
    assert result["llm_requests_used"] == 3

    def failed(_request):
        return Failure(
            error={"code": "INVALID_INPUT", "message": "Test failure", "trace_id": "test"}
        )

    result = evaluate([path], failed)
    assert result["failures"]
    assert result["llm_requests_used"] is None
    assert result["compliance"]["coverage"] == 0


def test_parameter_validation_and_source_binding(tmp_path):
    params = json.loads((ROOT / "evals/generators/cases.json").read_text())
    params["cases"][0]["sccr_range_ka"] = [120, 65]
    with pytest.raises(ValueError, match="ordered"):
        GeneratorParameters.model_validate(params)
    params["cases"][0]["sccr_range_ka"] = [100, 120]
    params["cases"][0]["unexpected"] = True
    with pytest.raises(ValueError, match="Extra inputs"):
        GeneratorParameters.model_validate(params)
    choices = json.loads((ROOT / "data/demo_project/spec_parameters.json").read_text())
    choices["source_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="Source changed"):
        build_spec(ROOT / "data/sources/UFGS 26 23 00.pdf", choices, tmp_path)
