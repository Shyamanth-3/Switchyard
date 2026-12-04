"""Table helpers: header cells, footnote flags and table references."""

import re

from procurement_core.schemas.common import TableRef
from procurement_core.schemas.documents import ParsedDocument, ParsedPage, ParsedTable, TableCell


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


CONNECTORS = {"for", "at", "and", "or", "of", "to", "with", "in", "by", "from", "per", "on"}


def _continues(above: str, below: str) -> bool:
    """True if `below` reads as the rest of the phrase that ends `above`."""
    words = above.split()
    return bool(words) and (
        above.rstrip().endswith((",", "-"))
        or words[-1].lower() in CONNECTORS
        or below[:1].islower()
    )


def _ruled_between(above: TableCell, below: TableCell, rules) -> bool:
    if not (above.bbox and below.bbox):
        return False
    top, end = above.bbox.y0 + 2, below.bbox.y1 - 2
    x0, x1 = below.bbox.x0, below.bbox.x1
    return any(top < y < end and lx0 < x1 and lx1 > x0 for y, lx0, lx1 in rules)


def join_wrapped(cells: list[TableCell], rules: list[tuple[float, float, float]] = ()) -> None:
    """Join a wrapped line to the cell above when no ruled line separates them.

    A row holding a single non-empty cell, with no row label, right below a cell whose phrase
    it continues ("..., for" / "0.5 seconds"), is moved into that cell. The row is left empty.
    `rules` are the page's horizontal lines as (y, x0, x1).
    """
    at = {(c.row, c.col): c for c in cells}
    for cell in sorted(cells, key=lambda c: (c.row, c.col)):
        filled = [c for c in cells if c.row == cell.row and c.text.strip()]
        above = at.get((cell.row - 1, cell.col))
        if (
            filled != [cell]
            or cell.col == 0
            or above is None
            or not _continues(above.text, cell.text.strip())
            or _ruled_between(above, cell, rules)
        ):
            continue
        above.text = f"{above.text.rstrip()} {cell.text.strip()}"
        above.footnote_markers = above.footnote_markers + cell.footnote_markers
        if above.bbox and cell.bbox:
            above.bbox = above.bbox.model_copy(
                update={
                    "x0": min(above.bbox.x0, cell.bbox.x0),
                    "y1": max(above.bbox.y1, cell.bbox.y1),
                }
            )
        cell.text, cell.footnote_markers = "", []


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


# '254V AC', '0.5 s': a number and its unit. Such a cell is a condition, not a reading.
_CONDITION = re.compile(r"^\d[\d.,]*\s*[A-Za-z\u00b0%]")
_CONTINUED = re.compile(r"\b(?:continued|cont['\u2019]?d|cont\.)", re.I)
_TABLE_NUMBER = re.compile(r"\btable\s+([\w.-]+)", re.I)


def _lines(text: str) -> list[str]:
    return [" ".join(x.split()) for x in text.splitlines() if x.strip()]


def is_condition(text: str) -> bool:
    lines = _lines(text)
    return bool(lines) and all(_CONDITION.match(x) for x in lines)


def earlier_table(document: ParsedDocument, table: ParsedTable) -> ParsedTable | None:
    """The table this one continues, on an earlier page."""
    every = [t for p in document.pages for t in p.tables] + document.tables
    return next((t for t in every if t.table_id == table.continues_table_id), None)


def table_pages(document: ParsedDocument, table: ParsedTable) -> list[int]:
    """Every page a joined table spans, in order, whichever part is given. Empty if not joined."""
    every = [t for p in document.pages for t in p.tables]
    ids = {table.table_id}
    while True:
        more = {t.continues_table_id for t in every if t.table_id in ids} - {None}
        more |= {t.table_id for t in every if t.continues_table_id in ids}
        if more <= ids:
            break
        ids |= more
    pages = sorted({t.page for t in every if t.table_id in ids and t.page})
    return pages if len(pages) > 1 else []


def full_headers(document: ParsedDocument, table: ParsedTable, col: int) -> list[str]:
    """Headers above a column. A continued part with none of its own uses the earlier part's."""
    if not any(c.is_header for c in table.cells) and (earlier := earlier_table(document, table)):
        return full_headers(document, earlier, col)
    return column_headers(table, col)


def _conditions(
    document: ParsedDocument, table: ParsedTable, row: int, col: int
) -> list[list[str]]:
    """Condition cells to the left of a value, in columns that have no header of their own."""
    out = []
    for c in sorted(table.cells, key=lambda c: c.col):
        if not (c.row <= row < c.row + c.row_span and 0 < c.col and c.col + c.col_span <= col):
            continue
        # A header that starts in the first column only names the row labels.
        own = any(
            h.is_header and h.text.strip() and 0 < h.col <= c.col < h.col + h.col_span
            for t in (table, earlier_table(document, table))
            if t
            for h in t.cells
        )
        if not own and not c.is_header and is_condition(c.text):
            out.append(_lines(c.text))
    return out


def cell_values(
    document: ParsedDocument, table: ParsedTable, row: int, col: int
) -> list[tuple[str, TableRef]]:
    """Each value in a cell, with the headers and conditions that apply to it.

    Lines are matched to conditions only when there are equally many. Otherwise every possible
    condition is listed in one entry joined by ' | ', which means: ask a human.
    """
    cell = next(
        (
            c
            for c in table.cells
            if c.row <= row < c.row + c.row_span and c.col <= col < c.col + c.col_span
        ),
        None,
    )
    if cell is None or not cell.text.strip():
        return []
    # A value spread over several columns gets only the headers they all share.
    over = [full_headers(document, table, c) for c in range(cell.col, cell.col + cell.col_span)]
    headers = [h for h in over[0] if all(h in other for other in over)]
    conditions = [] if cell.is_header else _conditions(document, table, row, cell.col)
    lines = _lines(cell.text)
    many = max((len(c) for c in conditions), default=1)
    split = len(lines) == many > 1 and all(len(x.split()) <= 2 for x in lines)
    pages = table_pages(document, table)
    values = lines if split else [cell.text]
    out = []
    for i, value in enumerate(values):
        found = []
        for c in conditions:
            if len(c) == 1:
                found.append(c[0])
            elif split and len(c) == many:
                found.append(c[i])
            else:
                found.append(" | ".join(c))
        ref = TableRef(
            table_id=table.table_id,
            row=row,
            col=col,
            sheet=table.sheet,
            column_headers=headers + found,
            pages=pages,
        )
        out.append((value, ref))
    return out


def make_table_ref(document: ParsedDocument, table: ParsedTable, row: int, col: int) -> TableRef:
    """Reference to a whole cell. Use cell_values() when a cell may hold several values."""
    values = cell_values(document, table, row, col)
    if len(values) == 1:
        return values[0][1]
    ref = TableRef(
        table_id=table.table_id,
        row=row,
        col=col,
        sheet=table.sheet,
        pages=table_pages(document, table),
    )
    if not values:
        ref.column_headers = full_headers(document, table, col)
        return ref
    for position in zip(*(r.column_headers for _, r in values), strict=True):
        ref.column_headers.append(" | ".join(dict.fromkeys(position)))
    return ref


def _edges(table: ParsedTable) -> list[float]:
    left: dict[int, float] = {}
    for c in table.cells:
        if c.bbox:
            left[c.col] = min(left.get(c.col, c.bbox.x0), c.bbox.x0)
    return [left[k] for k in sorted(left)]


def _title(page: ParsedPage, table: ParsedTable) -> str:
    """The first row plus the text just above the table."""
    above = [
        b.text
        for b in page.blocks
        if b.bbox and table.bbox and 0 <= table.bbox.y0 - b.bbox.y1 + 3 < 30
    ]
    return " ".join([*above, *(c.text for c in table.cells if c.row == 0)])


def _header_key(table: ParsedTable) -> list[str]:
    cells = sorted(table.cells, key=lambda c: (c.row, c.col))
    return ["".join(c.text.split()) for c in cells if c.is_header and c.text.strip()]


def link_split_tables(pages: list[ParsedPage]) -> None:
    """Link the first table on a page to the last one on the page before, if it carries on.

    The parts stay on their own pages, so every cell keeps its exact page.
    """
    for before, after in zip(pages, pages[1:], strict=False):
        if not before.tables or not after.tables:
            continue
        a = max(before.tables, key=lambda t: t.bbox.y1 if t.bbox else 0)
        b = min(after.tables, key=lambda t: t.bbox.y0 if t.bbox else 0)
        if not (a.bbox and b.bbox):
            continue
        left, right = _edges(a), _edges(b)
        if len(left) != len(right) or any(
            abs(x - y) > 10 for x, y in zip(left, right, strict=True)
        ):
            continue
        titles = _title(before, a), _title(after, b)
        numbers = [m[1].lower() if (m := _TABLE_NUMBER.search(t)) else None for t in titles]
        if all(numbers) and numbers[0] != numbers[1]:
            continue
        said = bool(_CONTINUED.search(titles[1]))
        # Without the word "continued": the break must be at the page edges.
        height = before.height or 0
        at_edges = height and a.bbox.y1 > 0.8 * height and b.bbox.y0 < 0.25 * height
        keys = _header_key(a), _header_key(b)
        same_headers = bool(keys[0]) and keys[0] == keys[1]
        if said or (at_edges and (same_headers or (keys[0] and not keys[1]))):
            b.continues_table_id = a.table_id
