"""Split a CSI three-part spec into paragraphs. Plain code, no LLM."""

import re
from dataclasses import dataclass, field

from procurement_core.ingest.normalize import normalize_text
from procurement_core.schemas.common import ParagraphRef
from procurement_core.schemas.documents import ParsedDocument

_STARS = re.compile(r"^\s*\*{10,}\s*(NOTE\b.*)?$", re.I)
_NOTE = re.compile(r"^\s*(\*+\s*)?NOTE\s*:", re.I)
_PART = re.compile(r"^[\[\]\s]*PART\s+([1-3])\b", re.I)
_SECTION = re.compile(r"^[\[\]\s]*([1-3](?:\.\d{1,2})+)\s+(?=[A-Z])(.{2,100})$")
_LETTER = re.compile(r"^[\[\]\s]*([A-Za-z])\.\s+\S")
_SD = re.compile(r"^[\[\]\s]*SD-(\d{2})\b")
_RUNNING_HEAD = re.compile(r"^\s*SECTION \d\d \d\d \d\d.*\bPage \d+\s*$|^\s*Page \d+\s*$", re.I)
_TOC_LINE = re.compile(r"\.{4,}\s*\d+\s*$")


def flat(text: str) -> str:
    """Normalized text on one line; ingest keeps line breaks."""
    return " ".join(normalize_text(text).split())


@dataclass(frozen=True)
class Line:
    text: str
    page: int | None
    paragraph: ParagraphRef | None
    section_path: str | None = None
    ocr: bool = False


@dataclass
class Unit:
    """One lettered paragraph, one unlettered paragraph, or one submittal list entry."""

    section: str
    title: str
    letter: str | None = None
    sd: str | None = None
    lines: list[Line] = field(default_factory=list)
    optional: bool = False  # inside a bracket that opened in an earlier paragraph
    intro: str = ""  # unlettered text that leads into the lettered paragraphs
    base_id: str = ""

    @property
    def text(self) -> str:
        return flat("\n".join(line.text for line in self.lines))


def _lines(doc: ParsedDocument) -> list[tuple[Line, str | None]]:
    """Return lines in reading order with the parser's section number, if it gave one."""
    out = []
    groups = [(p.page, p.used_ocr, p.blocks, p.normalized_text) for p in doc.pages]
    for page, ocr, blocks, text in [*groups, (None, False, doc.blocks, "")]:
        if not blocks:
            out += [(Line(t, page, None, None, ocr), None) for t in text.splitlines()]
        for b in blocks:
            ref = None
            if b.paragraph_index is not None:
                ref = ParagraphRef(
                    section_number=b.section_number, paragraph_index=b.paragraph_index
                )
            where = b.page or page
            out += [
                (Line(t, where, ref, b.section_path, ocr), b.section_number)
                for t in b.text.splitlines()
            ]
    return out


def _without_notes(lines: list[tuple[Line, str | None]]) -> list[tuple[Line, str | None]]:
    """Drop spec-writer NOTE blocks, which sit between two rows of stars."""
    out, i = [], 0
    while i < len(lines):
        text = lines[i][0].text
        following = next((x[0].text for x in lines[i + 1 :] if x[0].text.strip()), "")
        if _STARS.match(text) and (_NOTE.match(following) or re.search(r"NOTE\s*:", text, re.I)):
            end = i + 1
            while end < len(lines) and not _STARS.match(lines[end][0].text):
                end += 1
            # An unclosed NOTE must not swallow the spec: drop only the star row.
            i = end + 1 if end < len(lines) else i + 1
            continue
        if not _STARS.match(text):
            out.append(lines[i])
        i += 1
    return out


def _number(section: str) -> list[int]:
    return [int(n) for n in section.split(".")]


def split_units(doc: ParsedDocument) -> list[Unit]:
    """Return Part 2 paragraphs and the submittals list, each with its requirement ID base."""
    lines = _without_notes(_lines(doc))
    starts = [i for i, (line, _) in enumerate(lines) if _is_part(line.text, "1")]
    if starts:
        lines = lines[starts[-1] :]  # the last PART 1 heading is the body; earlier ones are the TOC

    units: list[Unit] = []
    section, title, part = "", "", ""
    current: Unit | None = None
    last_letter = ""
    depth = 0
    for line, given in lines:
        text = line.text
        # Brackets before the first word decide whether this whole paragraph is optional.
        prefix = re.match(r"[\[\]\s]*", text)[0]
        inside = _depth(depth, prefix) > 0
        depth = _depth(depth, text)
        if text.strip() and not text.strip("[] 	"):
            continue
        if not text.strip() or _RUNNING_HEAD.match(text) or _TOC_LINE.search(text):
            continue
        if (m := _PART.match(text)) and len(text) < 60:
            part, section, current = m[1], "", None
            continue
        m = _SECTION.match(text)
        if m and (given == m[1] or _next_section(m[1], section, part)):
            section, title, current, last_letter = m[1], m[2].strip(" ]"), None, ""
            continue
        if given and re.fullmatch(r"[1-3](\.\d+)+", given) and _next_section(given, section, part):
            # The parser knows the section although the heading carries no number.
            section, current, last_letter = given, None, ""
            title = line.section_path or text.strip()
        if not section or not _wanted(section, title):
            continue
        if m := _SD.match(text):
            current = Unit(section, title, sd=m[1], lines=[])
            continue
        if current and current.sd:
            entry = units[-1] if units and units[-1].sd == current.sd and units[-1].lines else None
            if entry and _continues(entry, text):
                entry.lines.append(line)
            else:
                units.append(Unit(section, title, sd=current.sd, lines=[line], optional=inside))
            continue
        m = _LETTER.match(text)
        # An "A." paragraph can hold its own "a." list, which stays inside it.
        if m and (not last_letter or (m[1].isupper() == last_letter.isupper())):
            if m[1] > last_letter:
                last_letter = m[1]
                current = Unit(section, title, letter=m[1].lower(), optional=inside)
                units.append(current)
        if current is None:
            current = Unit(section, title, optional=inside)
            units.append(current)
        current.lines.append(line)
    return _with_ids(units)


def _depth(depth: int, text: str) -> int:
    for char in text:
        if char == "[":
            depth += 1
        elif char == "]":
            depth = max(0, depth - 1)
    return depth


def _is_part(text: str, number: str) -> bool:
    m = _PART.match(text)
    return bool(m and m[1] == number and len(text) < 60)


def _next_section(found: str, current: str, part: str) -> bool:
    """Reject numbers in running text: headings stay in their part and only move forward."""
    if part and found.split(".")[0] != part:
        return False
    return not current or _number(found) > _number(current)


def _wanted(section: str, title: str) -> bool:
    return section.startswith("2.") or "SUBMITTAL" in title.upper()


def _continues(entry: Unit, text: str) -> bool:
    previous = entry.lines[-1].text.rstrip()
    return previous.endswith(",") or text.lstrip()[:1].islower()


def slug(text: str, limit: int = 60) -> str:
    out = ""
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        longer = f"{out}-{word}" if out else word
        if len(longer) > limit:
            return out or word[:limit]
        out = longer
    return out


def document_name(unit: Unit) -> str:
    """'Switchgear Design Tests; G, AE' -> 'Switchgear Design Tests'."""
    return re.split(r"[;\[]", unit.text.lstrip("[] "))[0].strip(" ]")


def _with_ids(units: list[Unit]) -> list[Unit]:
    intros = {u.section: u.text for u in units if not u.letter and not u.sd}
    for u in units:
        if u.sd:
            u.base_id = f"{u.section}-sd{u.sd}-{slug(document_name(u))}".rstrip("-")
        elif u.letter:
            u.base_id, u.intro = f"{u.section}-{u.letter}", intros.get(u.section, "")
        else:  # unlettered text, including the lead-in to a lettered list
            u.base_id = u.section
    return units
