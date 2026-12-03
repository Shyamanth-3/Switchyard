"""Generate labeled synthetic documents without calling an LLM or a specialist."""

import argparse
import json
from decimal import Decimal
from pathlib import Path

from evals.citations import collect_evidence, normalize, verifies
from evals.generators.artifacts import readback, write_pdf, write_spec_pdf, write_xlsx
from evals.generators.spec import build_spec
from evals.models import EvalInput, GeneratorParameters, GroundTruth, Seed
from procurement_core.schemas.bids import (
    Alternate,
    AwardRecommendation,
    Bid,
    Exclusion,
    LeveledCell,
    LeveledComparison,
    LeveledTotal,
    PricedItem,
    ScopeItem,
)
from procurement_core.schemas.common import Evidence
from procurement_core.schemas.documents import DocumentRecord
from procurement_core.schemas.findings import ComplianceFinding, ComplianceReport
from procurement_core.schemas.requirements import Requirement, RequirementSet

ROOT = Path(__file__).resolve().parents[2]
STATS = {"latency_seconds": 0, "cost_usd": 0}
REVIEW = {"confidence": 1, "needs_human_review": False}


def envelope_fields(case_id: str) -> dict:
    return {"run_id": case_id, "trace_id": case_id, "stats": STATS}


def cite(doc_id: str, quote: str, parsed: dict) -> Evidence:
    doc = parsed[doc_id]
    quote = normalize(quote)
    for page in doc.pages:
        if quote in normalize(page.normalized_text):
            return Evidence(document_id=doc_id, page=page.page, quote=quote, verified=True)
    for table in doc.tables:
        for cell in table.cells:
            if quote in normalize(cell.text):
                return Evidence(
                    document_id=doc_id,
                    quote=quote,
                    verified=True,
                    table_ref={
                        "table_id": table.table_id,
                        "sheet": table.sheet,
                        "row": cell.row,
                        "col": cell.col,
                    },
                )
    raise ValueError(f"Unverifiable fixture quote in {doc_id}: {quote!r}")


def requirements(parsed: dict) -> RequirementSet:
    definitions = [
        (
            "2.2.1-c",
            "2.2.1",
            "numeric",
            "assembly SCCR",
            "Short-circuit current rating: 100000 rms symmetrical amperes",
            100,
            "kA",
            "assembly SCCR",
        ),
        (
            "2.2.1-g",
            "2.2.1",
            "numeric",
            "short-time withstand",
            "SYNTHETIC Project Alpha addition: short-time withstand current must be at least "
            "100 kA rms symmetrical at 480 V AC, 60 Hz, for 0.5 seconds.",
            100,
            "kA",
            "short-time withstand",
        ),
        (
            "2.2.3-a",
            "2.2.3",
            "numeric",
            "breaker interrupting rating",
            "short-circuit current rating of 100000 rms amperes symmetrical at 480 volts.",
            100,
            "kA",
            "breaker interrupting",
        ),
        (
            "2.2.6-a",
            "2.2.6",
            "feature",
            "remote racking",
            "Provide a remote racking mechanism",
            None,
            None,
            None,
        ),
        (
            "2.2.7-c",
            "2.2.7",
            "feature",
            "main ground-fault protection",
            "Ground fault protection: residual type sensing on the main breaker.",
            None,
            None,
            None,
        ),
        (
            "2.2.1-f",
            "2.2.1",
            "feature",
            "service equipment labeling",
            "Equipment must be labeled suitable for use as service equipment.",
            None,
            None,
            None,
        ),
        (
            "2.2.3-d",
            "2.2.3",
            "feature",
            "relay communications",
            "Protective relay. Provide relays capable of communicating with Modbus TCP",
            None,
            None,
            None,
        ),
        (
            "1.4-sd06-switchgear-design-tests",
            "1.4",
            "document",
            "design test report",
            "Switchgear Design Tests; G, AE",
            None,
            None,
            None,
        ),
    ]
    result = []
    for rid, paragraph, kind, subject, quote, value, unit, term in definitions:
        kwargs = {}
        if kind == "numeric":
            basis = {
                "voltage_v": 480,
                "current_type": "ac",
                "frequency_hz": 60,
                "rating_term": term,
            }
            if rid == "2.2.1-g":
                basis["duration_s"] = 0.5
            kwargs = {
                "comparator": "minimum",
                "value": {
                    "value_min": value,
                    "value_max": value,
                    "unit": unit,
                    "basis": basis,
                },
            }
        result.append(
            Requirement(
                requirement_id=rid,
                paragraph=paragraph,
                spec_document_id="alpha-spec",
                kind=kind,
                subject=subject,
                text=quote,
                evidence=cite("alpha-spec", quote, parsed),
                **REVIEW,
                **kwargs,
            )
        )
    return RequirementSet(
        spec_document_id="alpha-spec", requirements=result, **envelope_fields("alpha-requirements")
    )


def submittal_rows(case: dict) -> dict[str, str]:
    voltage = case.get("rating_voltage_v", 480)
    basis = "voltage basis not stated" if voltage is None else f"at {voltage} V AC, 60 Hz"
    low, high = case.get("sccr_range_ka") or [case.get("sccr_ka", 100)] * 2
    rating = f"{low:g}" if low == high else f"{low:g}-{high:g}"
    unit = case.get("breaker_unit", "kA")
    breaker = case.get("breaker_ka", 100)
    display = f"{breaker * 1000:,.0f}" if unit == "A" else f"{breaker:g}"
    rows = {
        "2.2.1-c": f"Assembly SCCR | {rating} kA rms symmetrical {basis}",
        "2.2.1-g": "Short-time withstand | 100 kA rms symmetrical at 480 V AC, 60 Hz, "
        f"for {case.get('duration_s', 0.5):g} seconds",
        "2.2.3-a": f"Breaker interrupting rating | {display} {unit} "
        "rms symmetrical at 480 V AC, 60 Hz",
        "2.2.6-a": "Remote racking | Provided, operable from at least 20 feet away",
        "2.2.7-c": "Main breaker ground-fault protection | Residual type sensing provided",
        "2.2.1-f": "Equipment label | Suitable for use as service equipment",
        "2.2.3-d": "Protective relay communications | Modbus TCP over Ethernet",
    }
    if case.get("omit_remote_racking"):
        del rows["2.2.6-a"]
    return rows


def numeric_verdict(rid: str, case: dict) -> tuple[str, str]:
    """Fixture arithmetic only: not a replacement for the production validators."""
    if rid == "2.2.1-c":
        if case.get("rating_voltage_v", 480) is None:
            return "insufficient_data", "Submittal omits the voltage basis."
        if case.get("rating_voltage_v", 480) != 480:
            return "not_comparable", "SCCR voltage basis differs from required 480 V."
        low, high = case.get("sccr_range_ka") or [case.get("sccr_ka", 100)] * 2
    elif rid == "2.2.1-g":
        if case.get("duration_s", 0.5) != 0.5:
            return "not_comparable", "Duration differs from SYNTHETIC 0.5-second requirement."
        low = high = 100
    else:
        low = high = case.get("breaker_ka", 100)
    if low >= 100:
        return "complies", "Entire stated rating range meets the minimum on the same basis."
    if high < 100:
        return "deviates", "Entire stated rating range is below the minimum on the same basis."
    return "insufficient_data", "Range crosses the minimum; obtain the offered configuration."


def compliance(case: dict, reqs: RequirementSet, rows: dict, parsed: dict) -> ComplianceReport:
    sub_ids = [key for key in parsed if key.startswith("submittal-") or key == "design-tests"]
    findings = []
    for req in reqs.requirements:
        rid = req.requirement_id
        quote = rows.get(rid)
        doc_id = "submittal-a"
        if req.kind == "document":
            doc_id = "design-tests"
            quote = None if case.get("omit_design_tests") else "Design test report supplied"
        status, reason = ("complies", "Required feature is explicitly stated.")
        if quote is None:
            status, reason = "missing", "No required statement/document in the submitted package."
        elif req.kind == "numeric":
            status, reason = numeric_verdict(rid, case)
        kwargs = {}
        if quote is None:
            kwargs["pages_searched"] = [
                {"document_id": did, "page": page.page}
                for did in sub_ids
                for page in parsed[did].pages
            ]
        else:
            kwargs["submittal_evidence"] = [cite(doc_id, quote, parsed)]
        # Qualitative truth labels are human-reviewable; no invented concept equivalence.
        review = req.kind != "numeric" and quote is not None
        review = review or status in {"missing", "not_comparable", "insufficient_data"}
        outcome = {"complies": "pass", "deviates": "fail"}.get(status, status)
        by_llm = req.kind != "numeric" and quote is not None
        if not by_llm and status != "missing":
            kwargs["validation"] = {"outcome": outcome, "reason": reason}
        findings.append(
            ComplianceFinding(
                finding_id=f"{case['id']}:{rid}",
                requirement_id=rid,
                requirement_kind=req.kind,
                submittal_document_ids=sub_ids,
                status=status,
                decided_by="llm_verified_quote" if by_llm else "validator",
                spec_evidence=req.evidence,
                confidence=1,
                needs_human_review=review,
                review_hint=f"Review {rid} against submitted package: {reason}" if review else None,
                **kwargs,
            )
        )
    return ComplianceReport(
        spec_document_id="alpha-spec",
        submittal_document_ids=sub_ids,
        findings=findings,
        **envelope_fields(case["id"]),
    )


SCOPE = [
    ScopeItem(
        scope_item_id="switchgear", description="Switchgear assembly", requirement_ids=["2.2.1-c"]
    ),
    ScopeItem(
        scope_item_id="remote-racking",
        description="Remote racking mechanism",
        requirement_ids=["2.2.6-a"],
    ),
    ScopeItem(
        scope_item_id="design-tests",
        description="Design-test documentation",
        requirement_ids=["1.4-sd06-switchgear-design-tests"],
    ),
]


def bid_lines(case: dict, vendor: str, price: str, alternate: str) -> list[str]:
    lines = [
        f"Vendor {vendor.upper()} Electric - SYNTHETIC BID - Project Alpha",
        "Fictional vendor; all prices are synthetic test values, not market estimates.",
        f"Base price: USD {price}",
        "Switchgear assembly: included",
        "Design-test documentation: included",
    ]
    status = case.get("bid_scope", "included")
    if status == "included":
        lines.append("Remote racking mechanism: included")
    elif status == "excluded":
        lines.extend(
            [
                "Remote racking mechanism: see footnote 1",
                "Footnote 1: Remote racking mechanism excluded from base price.",
            ]
        )
    elif status == "priced_separately":
        lines.append(f"Alternate 1: Remote racking mechanism separately priced: USD {alternate}")
    return lines


def comparison(case: dict, parameters: dict, parsed: dict) -> LeveledComparison:
    bids, cells, totals = [], [], []
    for vendor, extension in [("a", "pdf"), ("b", "xlsx")]:
        doc_id = f"bid-{vendor}-{extension}"
        bid_id = f"bid-{vendor}"
        price = parameters["base_price_usd"][vendor]
        money = {"amount": price, "currency": "USD"}
        bid = Bid(
            bid_id=bid_id,
            vendor_id=f"vendor-{vendor}",
            vendor_name=f"Vendor {vendor.upper()} Electric",
            document_ids=[doc_id],
            base_price={
                "description": "Base price",
                "price": money,
                "evidence": [cite(doc_id, f"Base price: USD {price}", parsed)],
            },
            **REVIEW,
        )
        status = case.get("bid_scope", "included")
        for scope, quote in [
            ("switchgear", "Switchgear assembly: included"),
            ("design-tests", "Design-test documentation: included"),
            ("remote-racking", "Remote racking mechanism: included"),
        ]:
            cell_status = status if scope == "remote-racking" else "included"
            evidence = []
            stated = None
            if cell_status == "excluded":
                quote = "Footnote 1: Remote racking mechanism excluded from base price."
            elif cell_status == "priced_separately":
                quote = (
                    "Alternate 1: Remote racking mechanism separately priced: USD "
                    + parameters["alternate_price_usd"]
                )
                stated = {"amount": parameters["alternate_price_usd"], "currency": "USD"}
            if cell_status != "not_mentioned":
                evidence = [cite(doc_id, quote, parsed)]
            cells.append(
                LeveledCell(
                    scope_item_id=scope,
                    bid_id=bid_id,
                    status=cell_status,
                    evidence=evidence,
                    stated_price=stated,
                    unpriced_gap=cell_status in {"excluded", "not_mentioned"},
                )
            )
            if scope == "remote-racking" and cell_status == "excluded":
                bid.exclusions.append(
                    Exclusion(description=quote, scope_item_id=scope, evidence=evidence)
                )
            elif scope == "remote-racking" and cell_status == "priced_separately":
                bid.alternates.append(
                    Alternate(
                        description=quote, scope_item_id=scope, price=stated, evidence=evidence
                    )
                )
            elif cell_status == "included":
                bid.items.append(
                    PricedItem(description=quote, scope_item_id=scope, evidence=evidence)
                )
        bids.append(bid)
        gap = status in {"excluded", "not_mentioned"}
        total = Decimal(price) + (
            Decimal(parameters["alternate_price_usd"]) if status == "priced_separately" else 0
        )
        totals.append(
            LeveledTotal(
                bid_id=bid_id,
                complete=not gap,
                total=None if gap else {"amount": str(total), "currency": "USD"},
                unpriced_scope_item_ids=["remote-racking"] if gap else [],
            )
        )
    return LeveledComparison(
        scope=SCOPE,
        bids=bids,
        cells=cells,
        totals=totals,
        recommendation=AwardRecommendation(
            recommended_bid_id=None,
            reasons=["Fixture labels scope only; award requires full project review."],
            confidence=0,
            needs_human_review=True,
            review_hint="Review technical compliance before award.",
        ),
        **envelope_fields(case["id"]),
    )


def make_case(case: dict, parameters: dict, reqs: RequirementSet, spec_path: Path, output: Path):
    folder = output / case["id"]
    folder.mkdir(parents=True, exist_ok=True)
    files = {"alpha-spec": spec_path}
    rows = submittal_rows(case)
    header = [
        "Vendor A Electric - SYNTHETIC SUBMITTAL - Project Alpha",
        "Fictional equipment. No real manufacturer or model is represented.",
    ]
    values = list(rows.values())
    if case.get("split_table"):
        pages = [
            header + ["Table 1 - Equipment ratings"] + values[:1],
            header + ["Table 1 continued - Equipment ratings"] + values[1:],
        ]
    else:
        pages = [header + ["Table 1 - Equipment ratings"] + values]
    files["submittal-a"] = folder / "submittal.pdf"
    write_pdf(files["submittal-a"], pages, table=True)
    if not case.get("omit_design_tests"):
        files["design-tests"] = folder / "design_tests.pdf"
        write_pdf(
            files["design-tests"],
            [
                [
                    "Vendor A Electric - SYNTHETIC DESIGN TEST DOCUMENT",
                    "Design test report supplied",
                    "Test references: IEEE C37.20.1 and UL 1558",
                    "Fixture attachment only; not a real test certificate or certification claim.",
                ]
            ],
        )
    for vendor, extension in [("a", "pdf"), ("b", "xlsx")]:
        path = folder / f"bid_{vendor}.{extension}"
        lines = bid_lines(
            case, vendor, parameters["base_price_usd"][vendor], parameters["alternate_price_usd"]
        )
        (write_pdf(path, [lines]) if extension == "pdf" else write_xlsx(path, lines))
        files[f"bid-{vendor}-{extension}"] = path
    parsed = {did: readback(path) for did, path in files.items()}
    report = compliance(case, reqs, rows, parsed)
    leveled = comparison(case, parameters, parsed)
    records = [
        DocumentRecord(
            document_id=did,
            project_id="project-alpha",
            vendor_id=None
            if did == "alpha-spec"
            else "vendor-b"
            if did == "bid-b-xlsx"
            else "vendor-a",
            document_type="spec"
            if did == "alpha-spec"
            else "bid"
            if did.startswith("bid-")
            else "submittal",
            sha256=parsed[did].sha256,
            filename=path.name,
            page_count=len(parsed[did].pages),
            parser_version=parsed[did].parser_version,
            ingested_at="2026-12-03T00:00:00Z",
        )
        for did, path in files.items()
    ]
    seeds = []
    for finding in report.findings:
        if finding.status != "complies":
            seeds.append(
                Seed(
                    issue=case["issue"],
                    target_ids=[finding.requirement_id],
                    expected=finding.status,
                    description=f"{finding.requirement_id}: {finding.status}; "
                    + (
                        finding.validation.reason
                        if finding.validation
                        else "Required statement or attachment omitted."
                    ),
                )
            )
    scope_status = case.get("bid_scope", "included")
    if scope_status != "included":
        seeds.append(
            Seed(
                issue=case["issue"],
                target_ids=["bid-a:remote-racking", "bid-b:remote-racking"],
                expected=scope_status,
                description="Scope seeded in both PDF and XLSX bids.",
            )
        )
    if not seeds or case.get("split_table"):
        seeds.append(
            Seed(
                issue=case["issue"],
                target_ids=["2.2.1-c"],
                expected=report.findings[0].status,
                description="Layout/unit/control challenge: no extra technical deviation implied.",
            )
        )
    truth = GroundTruth(
        input=EvalInput(
            case_id=case["id"],
            spec_document_id="alpha-spec",
            submittal_document_ids=report.submittal_document_ids,
            bid_document_ids=["bid-a-pdf", "bid-b-xlsx"],
            scored_requirement_ids=[r.requirement_id for r in reqs.requirements],
            files={did: path.resolve().relative_to(ROOT).as_posix() for did, path in files.items()},
            documents=records,
            scope=SCOPE,
        ),
        seeds=seeds,
        synthetic_requirement_ids=["2.2.1-g"],
        requirements=reqs,
        compliance=report,
        comparison=leveled,
        citation_reference=parsed,
    )
    for evidence in collect_evidence(truth):
        if not verifies(evidence, parsed):
            raise ValueError(f"Invalid generated citation: {evidence}")
    (folder / "ground_truth.json").write_text(truth.model_dump_json(indent=2), encoding="utf-8")
    (folder / "input.json").write_text(truth.input.model_dump_json(indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parameters", type=Path, default=ROOT / "evals/generators/cases.json")
    args = parser.parse_args()
    parameters = GeneratorParameters.model_validate_json(
        args.parameters.read_text(encoding="utf-8")
    ).model_dump(mode="json", exclude_unset=True)
    demo = ROOT / "data/demo_project"
    choices = json.loads((demo / "spec_parameters.json").read_text(encoding="utf-8"))
    text = build_spec(ROOT / "data/sources/UFGS 26 23 00.pdf", choices, demo)
    spec_path = demo / "project_alpha_spec.pdf"
    write_spec_pdf(spec_path, text)
    parsed = {"alpha-spec": readback(spec_path)}
    reqs = requirements(parsed)
    (demo / "requirements.json").write_text(reqs.model_dump_json(indent=2), encoding="utf-8")
    output = ROOT / "evals/dev"
    for case in parameters["cases"]:
        make_case(case, parameters, reqs, spec_path, output)
    manifest = {"cases": [f"{c['id']}/ground_truth.json" for c in parameters["cases"]]}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Generated {len(parameters['cases'])} dev cases; no LLM requests.")
    return 0
