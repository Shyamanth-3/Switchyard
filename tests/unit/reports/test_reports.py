from decimal import Decimal

import pymupdf
import pytest
from openpyxl import load_workbook

from procurement_core.reports.emails import draft_deviation_email, draft_exclusion_email
from procurement_core.reports.excel import write_compliance_matrix, write_leveling_sheet
from procurement_core.reports.highlight import render_highlight
from procurement_core.reports.summary import summarize
from procurement_core.schemas.bids import (
    AwardRecommendation,
    Bid,
    Exclusion,
    LeveledCell,
    LeveledComparison,
    LeveledTotal,
    PricedItem,
    ScopeItem,
    UserPrice,
)
from procurement_core.schemas.common import BBox, Evidence, Money, PageRef, RunStats
from procurement_core.schemas.findings import ComplianceFinding, ComplianceReport, ValidationResult
from procurement_core.schemas.requirements import Requirement, RequirementSet, StatedValue

RUN = {"run_id": "run-1", "trace_id": "trace-1", "stats": RunStats(latency_seconds=0)}
SCORE = {"confidence": 0.9, "needs_human_review": False}


@pytest.fixture
def compliance():
    spec = Evidence(document_id="spec", page=2, quote="Supply two filters.", verified=True)
    submittal = Evidence(document_id="submittal", page=3, quote="=One filter", verified=True)
    common = {
        "requirement_kind": "numeric",
        "submittal_document_ids": ["submittal"],
        "decided_by": "validator",
        "spec_evidence": spec,
    }
    return ComplianceReport(
        **RUN,
        spec_document_id="spec",
        submittal_document_ids=["submittal"],
        findings=[
            ComplianceFinding(
                **common,
                **SCORE,
                finding_id="finding-missing",
                requirement_id="2.1-b",
                status="missing",
                pages_searched=[PageRef(document_id="submittal", page=4)],
            ),
            ComplianceFinding(
                **common,
                finding_id="finding-deviation",
                requirement_id="2.1-a",
                status="deviates",
                confidence=0.8,
                needs_human_review=True,
                review_hint="Check the filter schedule on submittal page 3.",
                submittal_evidence=[submittal],
                validation=ValidationResult(outcome="fail", reason="One filter was offered."),
            ),
            ComplianceFinding(
                **common,
                **SCORE,
                finding_id="finding-complies",
                requirement_id="2.1-c",
                status="complies",
                submittal_evidence=[
                    Evidence(document_id="submittal", page=5, quote="Two filters", verified=True)
                ],
                validation=ValidationResult(outcome="pass", reason="Two filters were offered."),
            ),
        ],
    )


@pytest.fixture
def comparison():
    source = Evidence(document_id="bid-a", page=2, quote="Installation excluded.", verified=True)
    base_a = Evidence(document_id="bid-a", page=1, quote="Base USD 100", verified=True)
    base_b = Evidence(document_id="bid-b", page=1, quote="Base USD 120.50", verified=True)
    price = Money(amount=Decimal("120.50"), currency="USD")
    return LeveledComparison(
        **RUN,
        scope=[ScopeItem(scope_item_id="installation", description="Installation")],
        bids=[
            Bid(
                **SCORE,
                bid_id="a",
                vendor_id="vendor-a",
                vendor_name="=Vendor A",
                document_ids=["bid-a"],
                base_price=PricedItem(
                    description="Base", price=Money(amount=100, currency="USD"), evidence=[base_a]
                ),
                exclusions=[Exclusion(description="Installation excluded", evidence=[source])],
            ),
            Bid(
                **SCORE,
                bid_id="b",
                vendor_id="vendor-b",
                vendor_name="Vendor B",
                document_ids=["bid-b"],
                base_price=PricedItem(description="Base", price=price, evidence=[base_b]),
            ),
        ],
        cells=[
            LeveledCell(
                scope_item_id="installation",
                bid_id="a",
                status="excluded",
                unpriced_gap=True,
                evidence=[source],
            ),
            LeveledCell(
                scope_item_id="installation",
                bid_id="b",
                status="not_mentioned",
                unpriced_gap=False,
                user_price=UserPrice(
                    scope_item_id="installation", price=Money(amount=0, currency="USD")
                ),
            ),
        ],
        totals=[
            LeveledTotal(bid_id="a", complete=False, unpriced_scope_item_ids=["installation"]),
            LeveledTotal(bid_id="b", complete=True, total=price),
        ],
        recommendation=AwardRecommendation(
            **SCORE, recommended_bid_id="b", reasons=["Complete leveled total."], evidence=[base_b]
        ),
    )


def test_write_compliance_matrix(tmp_path, compliance):
    path = tmp_path / "compliance.xlsx"
    finding = compliance.findings[1]
    requirements = RequirementSet(
        **RUN,
        spec_document_id="spec",
        requirements=[
            Requirement(
                **SCORE,
                requirement_id="2.1-a",
                spec_document_id="spec",
                kind="numeric",
                subject="Filter quantity",
                text="Provide two filters.",
                comparator="equal",
                value=StatedValue(value_min=2, value_max=2),
                evidence=finding.spec_evidence,
            )
        ],
    )

    write_compliance_matrix(compliance, path, requirements=requirements)

    sheet = load_workbook(path).active
    assert sheet.freeze_panes == "B2"
    assert sheet.column_dimensions["B"].width > sheet.column_dimensions["A"].width
    assert sheet.auto_filter.ref == "A1:J4"
    assert [cell.value for cell in sheet[3]] == [
        "2.1-a",
        "Provide two filters.",
        "deviates",
        0.8,
        "validator",
        "Supply two filters.",
        "spec, p. 2",
        "=One filter",
        "submittal, p. 3",
        finding.review_hint,
    ]
    assert sheet["B2"].value == "Supply two filters."
    assert sheet["H2"].value is None
    assert sheet["H3"].data_type == "s"
    assert sheet["D3"].number_format == "0.0%"
    assert len({sheet[f"C{row}"].fill.fgColor.rgb for row in (2, 3, 4)}) == 3


def test_write_leveling_sheet(tmp_path, comparison):
    path = tmp_path / "bids.xlsx"
    write_leveling_sheet(comparison, path)

    sheet = load_workbook(path).active
    assert sheet.freeze_panes == "B2"
    assert sheet["B1"].value == "=Vendor A"
    assert sheet["B1"].data_type == "s"
    assert sheet["C1"].value == "Vendor B"
    assert sheet["A3"].value == "Installation\ninstallation"
    assert "Unpriced gap" in sheet["B3"].value
    assert sheet["B3"].fill.fgColor.rgb != sheet["C3"].fill.fgColor.rgb
    assert "User assumption (USD 0)" in sheet["C3"].value
    assert sheet["B4"].value == "Installation excluded (bid-a, p. 2)"
    assert sheet["B5"].value == 100
    assert sheet["C5"].value == sheet["C6"].value == 120.5
    assert sheet["C6"].number_format.startswith('"USD"')
    assert sheet["B6"].value == "Unavailable"
    assert sheet["B7"].value == "Incomplete"
    assert sheet["C7"].value == "Complete"


def test_summary_prioritizes_review_and_references_results(compliance, comparison):
    actions = summarize(compliance)
    assert [a.finding_ids for a in actions] == [["finding-deviation"], ["finding-missing"]]
    assert actions[0].priority < actions[1].priority
    assert actions[0].reason == compliance.findings[1].review_hint
    reversed_report = compliance.model_copy(update={"findings": compliance.findings[::-1]})
    assert summarize(reversed_report) == actions

    (award,) = summarize(comparison)
    assert [(ref.target_type, ref.target_id) for ref in award.result_refs] == [
        ("award", comparison.run_id),
        ("bid", "b"),
    ]
    comparison.recommendation = AwardRecommendation(
        confidence=0,
        needs_human_review=True,
        review_hint="Check the scope gap.",
        reasons=["Scope remains unresolved."],
    )
    (abstained,) = summarize(comparison)
    assert len(abstained.result_refs) == 1
    assert "Check the scope gap." in abstained.reason


def test_draft_emails_use_vendor_and_verified_quotes(compliance, comparison):
    email = draft_deviation_email("vendor-a", compliance)
    assert email is not None
    assert email.status == "draft" and email.vendor_id == "vendor-a"
    assert "finding-deviation" in email.body
    assert "finding-missing" not in email.body
    assert '"Supply two filters." (spec, page 2)' in email.body
    assert '"=One filter" (submittal, page 3)' in email.body
    assert email.evidence == [
        compliance.findings[1].spec_evidence,
        *compliance.findings[1].submittal_evidence,
    ]
    assert draft_deviation_email("vendor-a", compliance.model_copy(update={"findings": []})) is None

    bid = comparison.bids[0]
    bid.exclusions[0].evidence.append(
        Evidence(document_id="bid-a", page=3, quote="Unsupported claim")
    )
    email = draft_exclusion_email(bid)
    assert email is not None
    assert email.status == "draft" and email.vendor_id == bid.vendor_id
    assert '"Installation excluded." (bid-a, page 2)' in email.body
    assert "Unsupported claim" not in email.body
    assert email.evidence == bid.exclusions[0].evidence[:1]
    assert draft_exclusion_email(comparison.bids[1]) is None


def test_render_highlight_draws_boxes_and_search_matches(tmp_path):
    pdf = tmp_path / "source.pdf"
    output = tmp_path / "highlight.png"
    with pymupdf.open() as document:
        document.new_page(width=200, height=200)
        page = document.new_page(width=200, height=200)
        page.insert_text((50, 100), "Find this quote")
        search_box = page.search_for("Find this quote")[0]
        document.save(pdf)
    evidence = [
        Evidence(
            document_id="doc",
            page=2,
            quote="Box supplied by parser",
            verified=True,
            bbox=BBox(x0=20, y0=20, x1=40, y1=40),
        ),
        Evidence(document_id="doc", page=2, quote="Find this\nquote", verified=True),
        Evidence(
            document_id="doc",
            page=1,
            quote="Wrong page",
            verified=True,
            bbox=BBox(x0=130, y0=130, x1=150, y1=150),
        ),
        Evidence(
            document_id="doc",
            page=2,
            quote="Unverified box",
            bbox=BBox(x0=130, y0=130, x1=150, y1=150),
        ),
    ]

    render_highlight(pdf, 2, evidence, output)

    assert output.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    pixmap = pymupdf.Pixmap(str(output))
    assert (pixmap.width, pixmap.height) == (400, 400)
    for x, y in [(60, 40), (round(search_box.x0 + search_box.x1), round(2 * search_box.y0))]:
        red, green, blue = pixmap.pixel(x, y)
        assert red > green > blue
    assert pixmap.pixel(280, 260) == (255, 255, 255)
    with pytest.raises(ValueError, match="page must be between"):
        render_highlight(pdf, 0, evidence, output)
