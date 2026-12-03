"""Spec structure: CSI numbering, NOTE removal and table-of-contents skipping."""

import re
from dataclasses import dataclass, replace

from procurement_core.schemas.common import BBox
from procurement_core.schemas.documents import TextBlock


@dataclass
class Line:
    text: str
    page: int | None = None
    bbox: BBox | None = None
    markers: tuple[str, ...] = ()


_STARS = re.compile(r"^[\[\]\s]*\*{10,}[\[\]\s]*$")
_NOTE = re.compile(r"^\s*NOTE\s*:", re.I)
_FOOTER = re.compile(r"^\s*SECTION\s+[\d ]+\s+Page\s+\d+\s*$", re.I)
_PART = re.compile(r"^[\[\]\s]*PART\s+(\d+)\s*[-:–—]?\s*(.*)$")
_NUMBER = re.compile(r"^[\[\]\s]*(\d{1,2}(?:\.\d{1,2})+)(\s+)(\S.*)$")
_ITEM = re.compile(r"^[\[\]\s]*(?:[A-Za-z]\.|\d{1,2}\.|\((?:\d{1,2}|[a-z])\))\s+\S")
_TOC_END = re.compile(r"end of (?:section )?table of contents", re.I)


def part_heading(text: str) -> tuple[str, str] | None:
    match = _PART.match(text)
    return (match[1], match[2].strip()) if match else None


def number_heading(text: str) -> tuple[str, str] | None:
    """'2.2.1   Ratings'. A wrapped sentence such as '2.2 kV of' does not count."""
    match = _NUMBER.match(text)
    if not match:
        return None
    number, gap, title = match[1], match[2], match[3].strip()
    plain = re.sub(r"[\[\]]", "", title)
    wide = len(gap) > 1 or "\t" in gap
    if not plain[:1].isupper() or len(plain) > 90 or plain.endswith((".", ",", ";")):
        return None
    return (number, title) if wide or plain.isupper() else None


def is_heading(text: str) -> bool:
    return bool(part_heading(text) or number_heading(text))


def remove_notes(lines: list[Line]) -> list[Line]:
    """Drop spec-writer NOTE blocks, which sit between two lines of asterisks."""
    keep: list[Line] = []
    i = 0
    while i < len(lines):
        if not _STARS.match(lines[i].text):
            keep.append(lines[i])
            i += 1
            continue
        start = i + 1
        while start < len(lines) and (
            not lines[start].text.strip() or _FOOTER.match(lines[start].text)
        ):
            start += 1
        if start >= len(lines) or not _NOTE.match(lines[start].text):
            keep.append(lines[i])
            i += 1
            continue
        end = start
        while end < len(lines) and not _STARS.match(lines[end].text):
            end += 1
        nxt = end + 1
        if end >= len(lines) or (nxt < len(lines) and _NOTE.match(lines[nxt].text)):
            # The closing line is missing. Stop at the next heading rather than eat the spec.
            end = next((j for j in range(start + 1, end) if is_heading(lines[j].text)), end) - 1
        for line in lines[i : end + 1]:
            if _FOOTER.match(line.text):
                keep.append(line)
            elif _STARS.match(line.text) and (bracket := line.text.replace("*", "").strip()):
                keep.append(replace(line, text=bracket))  # an option bracket is not the note's
        i = end + 1
    return keep


def toc_range(lines: list[Line]) -> tuple[int, int]:
    """Start and end index of the table of contents; (0, 0) when there is none."""
    start = next((i for i, x in enumerate(lines) if "TABLE OF CONTENTS" in x.text.upper()), None)
    if start is None:
        return 0, 0
    for i in range(start, len(lines)):
        if _TOC_END.search(lines[i].text):
            return start, i + 1
    parts = [
        i for i in range(start, len(lines)) if (h := part_heading(lines[i].text)) and h[0] == "1"
    ]
    return (start, parts[1]) if len(parts) > 1 else (0, 0)


def _key(number: str) -> tuple[int, ...]:
    return tuple(int(n) for n in number.split("."))


def build_blocks(lines: list[Line]) -> list[TextBlock]:
    """Group spec lines into numbered blocks. Call after remove_notes."""
    start, end = toc_range(lines)
    blocks: list[TextBlock] = []
    group: list[Line] = []
    path: dict[int, str] = {}
    part: int | None = None
    last: tuple[int, ...] = ()
    number: str | None = None

    def flush(label: str) -> None:
        if not group:
            return
        boxes = [x.bbox for x in group if x.bbox]
        markers = list(dict.fromkeys(m for x in group for m in x.markers))
        index = len(blocks)
        blocks.append(
            TextBlock(
                block_id=f"b{index}",
                page=group[0].page,
                section_number=number,
                paragraph_index=index,
                text="\n".join(x.text.rstrip() for x in group).strip(),
                bbox=union(boxes),
                section_path=" > ".join(path[k] for k in sorted(path)) or None,
                label=label,
                footnote_markers=markers,
            )
        )
        group.clear()

    for i, line in enumerate(lines):
        if start <= i < end or not line.text.strip() or _STARS.match(line.text):
            flush("paragraph")
            continue
        if _FOOTER.match(line.text):
            flush("paragraph")
            continue
        heading = part_heading(line.text)
        if heading and (part is None or int(heading[0]) > part):
            flush("paragraph")
            part, number, last = int(heading[0]), None, ()
            path = {0: f"PART {heading[0]} {heading[1]}".strip()}
            group.append(line)
            flush("heading")
            continue
        heading = number_heading(line.text)
        # Numbers only go up, and belong to the current PART. Anything else is a cross-reference.
        if heading and part is not None and (key := _key(heading[0]))[0] == part and key > last:
            flush("paragraph")
            number, last = heading[0], key
            path = {k: v for k, v in path.items() if k < len(key) - 1}
            path[len(key) - 1] = f"{number} {heading[1].rstrip('[ ')}"
            group.append(line)
            flush("heading")
            continue
        if group and (_ITEM.match(line.text) or line.page != group[-1].page):
            flush("paragraph")
        elif group and line.bbox and group[-1].bbox:
            height = group[-1].bbox.y1 - group[-1].bbox.y0
            if line.bbox.y0 - group[-1].bbox.y1 > 0.8 * height:
                flush("paragraph")
        group.append(line)
    flush("paragraph")
    return blocks


def union(boxes: list[BBox]) -> BBox | None:
    if not boxes:
        return None
    return BBox(
        x0=min(b.x0 for b in boxes),
        y0=min(b.y0 for b in boxes),
        x1=max(b.x1 for b in boxes),
        y1=max(b.y1 for b in boxes),
    )
