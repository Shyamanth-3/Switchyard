"""Excel exports."""

from math import ceil
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, Cell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from procurement_core.schemas.bids import Bid, LeveledCell, LeveledComparison
from procurement_core.schemas.common import Evidence, Money
from procurement_core.schemas.findings import ComplianceReport
from procurement_core.schemas.requirements import RequirementSet

STATUS_COLORS = {
    "complies": "DCFCE7",
    "included": "DCFCE7",
    "deviates": "FECACA",
    "excluded": "FECACA",
    "missing": "FFEDD5",
    "not_mentioned": "FFEDD5",
    "not_comparable": "EDE9FE",
    "unclear": "EDE9FE",
    "insufficient_data": "FEF3C7",
    "priced_separately": "DBEAFE",
}
GAP_COLOR = "FDE68A"
XML_NONCHARACTERS = str.maketrans("", "", "\ufffe\uffff")


def _fill(color: str) -> PatternFill:
    return PatternFill(fill_type="solid", fgColor=color)


def _append(sheet: Worksheet, values: list) -> int:
    row = sheet.max_row + 1 if sheet["A1"].value is not None else 1
    line_count = 1
    for col, value in enumerate(values, 1):
        cell = sheet.cell(row, col)
        if isinstance(value, str):
            value = ILLEGAL_CHARACTERS_RE.sub("", value).translate(XML_NONCHARACTERS)
            cell.value = value
            cell.data_type = "s"  # Document text must never be interpreted as a formula.
            width = sheet.column_dimensions[cell.column_letter].width
            line_count = max(
                line_count,
                sum(max(1, ceil(len(line) / (width - 2))) for line in value.split("\n")),
            )
        else:
            cell.value = value
        cell.alignment = Alignment(vertical="top", wrap_text=True)
    sheet.row_dimensions[row].height = min(409, 8 + 16 * line_count)
    return row


def _setup(sheet: Worksheet, headers: list[str], widths: list[int]) -> None:
    for col, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(col)].width = width
    _append(sheet, headers)
    for cell in sheet[1]:
        cell.fill = _fill("24384B")
        cell.font = Font(bold=True, color="FFFFFF")
    sheet.freeze_panes = "B2"
    sheet.sheet_view.showGridLines = False


def _location(evidence: Evidence) -> str:
    if evidence.page is not None:
        return f"{evidence.document_id}, p. {evidence.page}"
    if evidence.table_ref:
        table = evidence.table_ref
        pages = ", ".join(map(str, table.pages))
        return (
            f"{evidence.document_id}, pp. {pages}"
            if pages
            else (f"{evidence.document_id}, table {table.table_id}")
        )
    if evidence.paragraph_ref:
        return f"{evidence.document_id}, paragraph index {evidence.paragraph_ref.paragraph_index}"
    return evidence.document_id


def _scope_text(cell: LeveledCell) -> str:
    lines = [str(cell.status).replace("_", " ").capitalize()]
    if cell.stated_price is not None:
        lines.append(f"{cell.stated_price.currency} {cell.stated_price.amount:,}")
    if cell.user_price is not None:
        price = cell.user_price.price
        lines.append(f"User assumption ({price.currency} {price.amount:,})")
        if cell.user_price.note:
            lines.append(cell.user_price.note)
    if cell.unpriced_gap:
        lines.append("Unpriced gap")
    lines.extend(_location(source) for source in cell.evidence if source.verified)
    return "\n".join(lines)


def _exclusions_text(bid: Bid) -> str:
    lines = []
    for exclusion in bid.exclusions:
        locations = [_location(source) for source in exclusion.evidence if source.verified]
        if locations:
            lines.append(f"{exclusion.description} ({'; '.join(locations)})")
    return "\n".join(lines)


def _write_money(cell: Cell, price: Money | None) -> None:
    if price is not None:
        cell.value = price.amount
        cell.number_format = f'"{price.currency}" #,##0.00########'


def write_leveling_sheet(comparison: LeveledComparison, path: Path) -> None:
    """Write the comparison using the supplied scope decisions and totals."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Bid leveling"
    bids = comparison.bids
    _setup(sheet, ["Scope item", *(bid.vendor_name for bid in bids)], [42, *([36] * len(bids))])
    _append(sheet, ["Bid ID", *(bid.bid_id for bid in bids)])

    cells = {(cell.scope_item_id, cell.bid_id): cell for cell in comparison.cells}
    for item in comparison.scope:
        scope_cells = [cells.get((item.scope_item_id, bid.bid_id)) for bid in bids]
        row = _append(
            sheet,
            [
                f"{item.description}\n{item.scope_item_id}",
                *(_scope_text(cell) if cell else "No comparison recorded" for cell in scope_cells),
            ],
        )
        for col, cell in enumerate(scope_cells, 2):
            if cell is not None:
                color = GAP_COLOR if cell.unpriced_gap else STATUS_COLORS[cell.status]
                sheet.cell(row, col).fill = _fill(color)

    exclusions = [_exclusions_text(bid) for bid in bids]
    exclusions_row = _append(
        sheet,
        [
            "Bid exclusions",
            *(text or "No verified exclusions reported" for text in exclusions),
        ],
    )
    totals = {total.bid_id: total for total in comparison.totals}
    base_row = _append(sheet, ["Base price", *(["Unavailable"] * len(bids))])
    total_row = _append(sheet, ["Leveled total", *(["Unavailable"] * len(bids))])
    status_row = _append(sheet, ["Total status", *(["No total recorded"] * len(bids))])
    for col, bid in enumerate(bids, 2):
        if exclusions[col - 2]:
            sheet.cell(exclusions_row, col).fill = _fill(STATUS_COLORS["excluded"])
        if bid.base_price is not None:
            _write_money(sheet.cell(base_row, col), bid.base_price.price)
        if total := totals.get(bid.bid_id):
            _write_money(sheet.cell(total_row, col), total.total)
            status = sheet.cell(status_row, col)
            status.value = "Complete" if total.complete else "Incomplete"
            if not total.complete:
                status.fill = _fill(GAP_COLOR)
    for cell in sheet[total_row]:
        cell.font = Font(bold=True)
    workbook.save(path)


def write_compliance_matrix(
    report: ComplianceReport, path: Path, *, requirements: RequirementSet | None = None
) -> None:
    """Write findings, using the verified spec quote when requirement text is unavailable."""
    if requirements is not None and requirements.spec_document_id != report.spec_document_id:
        raise ValueError("requirements must belong to the report's specification")
    texts = (
        {item.requirement_id: item.text for item in requirements.requirements}
        if requirements
        else {}
    )
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Compliance matrix"
    _setup(
        sheet,
        [
            "Requirement ID",
            "Requirement text",
            "Status",
            "Confidence",
            "Decided by",
            "Spec quote",
            "Spec page / locator",
            "Submittal quote",
            "Submittal page / locator",
            "Review hint",
        ],
        [20, 48, 22, 14, 24, 48, 24, 48, 24, 44],
    )
    for finding in report.findings:
        spec = finding.spec_evidence
        row = _append(
            sheet,
            [
                finding.requirement_id,
                texts.get(finding.requirement_id, spec.quote),
                str(finding.status),
                finding.confidence,
                finding.decided_by,
                spec.quote,
                _location(spec),
                "\n".join(item.quote for item in finding.submittal_evidence) or None,
                "\n".join(_location(item) for item in finding.submittal_evidence) or None,
                finding.review_hint,
            ],
        )
        sheet.cell(row, 3).fill = _fill(STATUS_COLORS[finding.status])
        sheet.cell(row, 4).number_format = "0.0%"
    sheet.auto_filter.ref = sheet.dimensions
    workbook.save(path)
