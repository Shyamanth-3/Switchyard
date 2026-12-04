"""Compare a value read by PyMuPDF with Docling's second opinion."""

import re

from procurement_core.evidence.verify import contains
from procurement_core.schemas.common import ErrorCode, Evidence, Warning
from procurement_core.schemas.documents import ParsedPage, ParsedTable, TableCell

from .normalize import normalize_text
from .tables import column_headers, row_label


def _same(a: str, b: str) -> bool:
    return _bare(a) == _bare(b)


def _bare(text: str) -> str:
    return re.sub(r"\s", "", normalize_text(text)).casefold()


def _cell_conflict(
    table: ParsedTable, cell: TableCell, second: ParsedPage
) -> tuple[str, str, str] | None:
    """What differs, PyMuPDF's reading and Docling's reading; None when they agree."""
    box = cell.bbox
    inside = []
    for other in second.tables:
        for c in other.cells:
            if not (c.bbox and c.text.strip()):
                continue
            x, y = (c.bbox.x0 + c.bbox.x1) / 2, (c.bbox.y0 + c.bbox.y1) / 2
            if box and box.x0 <= x <= box.x1 and box.y0 <= y <= box.y1:
                inside.append((other, c))
    inside.sort(key=lambda item: (item[1].row, item[1].col))
    value = " ".join(c.text for _, c in inside)
    if not inside or not _same(value, cell.text):
        return "value", cell.text, value
    other, match = inside[0]
    labels = row_label(table, cell.row), row_label(other, match.row)
    if cell.col and not _same(*labels):
        return "row label", *labels
    if not cell.is_header:
        for col in range(cell.col, cell.col + cell.col_span):
            ours = column_headers(table, col)
            theirs = column_headers(other, match.col + col - cell.col)
            # Docling may merge two header rows into one, so compare the joined text.
            if not _same("".join(ours), "".join(theirs)):
                return "column headers", " / ".join(ours), " / ".join(theirs)
    return None


def find_conflicts(evidence: Evidence, primary: ParsedPage, second: ParsedPage) -> list[Warning]:
    """TABLE_EXTRACTION_CONFLICT warnings for this evidence; empty when the parsers agree.

    Any warning means the finding needs human review. `second` comes from second_opinion().
    """

    def warn(what: str, ours: str, theirs: str, where: str, ref: str) -> Warning:
        return Warning(
            code=ErrorCode.TABLE_EXTRACTION_CONFLICT,
            message=(
                f"Page {primary.page}, {where}: the two parsers disagree on the {what}. "
                f"PyMuPDF: '{ours}'. Docling: '{theirs}'. Check the page by hand."
            ),
            document_id=evidence.document_id,
            page=primary.page,
            details={
                "document_id": evidence.document_id,
                "page": str(primary.page),
                "table_ref": ref,
                "value_a": ours,
                "value_b": theirs,
                "source_a": "pymupdf",
                "source_b": "docling",
            },
        )

    ref = evidence.table_ref
    if ref is None:
        tables = " ".join(c.text for t in second.tables for c in t.cells)
        if contains(f"{second.normalized_text} {tables}", evidence.quote):
            return []
        return [warn("text", evidence.quote, "", "text", "")]
    table = next((t for t in primary.tables if t.table_id == ref.table_id), None)
    cells = [
        c
        for c in (table.cells if table else [])
        if c.text.strip()
        and (ref.row is None or c.row <= ref.row < c.row + c.row_span)
        and (ref.col is None or c.col <= ref.col < c.col + c.col_span)
    ]
    if not cells:
        return [warn("cell", "", "", f"table {ref.table_id}", ref.model_dump_json())]
    out = []
    for c in cells:
        if conflict := _cell_conflict(table, c, second):
            where = f"table {table.table_id} row {c.row} column {c.col}"
            headers = ref.column_headers or column_headers(table, c.col)
            full = ref.model_copy(
                update={"row": c.row, "col": c.col, "column_headers": headers}
            ).model_dump_json()
            out.append(warn(*conflict, where, full))
    return out
