"""Table helpers: header cells, footnote flags and table references."""

import re

from procurement_core.schemas.common import TableRef
from procurement_core.schemas.documents import ParsedTable, TableCell


def mark_headers(cells: list[TableCell]) -> None:
    """Mark header rows. A lone first row with digits may be data, so it is left unmarked."""
    first: dict[int, TableCell] = {c.row: c for c in cells if c.col == 0}
    rows = sorted({c.row for c in cells})
    count = 0
    if 0 in first and first[0].text.strip():
        count = first[0].row_span if first[0].row_span > 1 else 0
    else:
        for row in rows:
            if row in first and first[row].text.strip():
                break
            count = row + 1
    if count >= len(rows):
        count = 0
    if not count and len(rows) > 1:
        top = [c.text for c in cells if c.row == 0 and c.text.strip()]
        count = int(len(top) > 1 and not any(re.search(r"\d", t) for t in top))
    for cell in cells:
        cell.is_header = cell.row < count


def column_headers(table: ParsedTable, col: int) -> list[str]:
    """Header texts above a column, top first."""
    over = [
        c
        for c in sorted(table.cells, key=lambda c: c.row)
        if c.is_header and c.col <= col < c.col + c.col_span
    ]
    return list(dict.fromkeys(" ".join(c.text.split()) for c in over if c.text.strip()))


def row_label(table: ParsedTable, row: int) -> str:
    """First-column text for a row, including a label that spans several rows."""
    return next(
        (c.text for c in table.cells if c.col == 0 and c.row <= row < c.row + c.row_span), ""
    )


def make_table_ref(table: ParsedTable, row: int, col: int) -> TableRef:
    """Reference to a cell, with its column headers."""
    return TableRef(
        table_id=table.table_id,
        row=row,
        col=col,
        sheet=table.sheet,
        column_headers=column_headers(table, col),
    )
