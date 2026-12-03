"""Text normalization and footnote-mark removal, shared by parsing and quote checks."""

import re
from collections.abc import Iterable

CIRCLED = "①-⑳❶-❿Ⓐ-ⓩ"
_SUPERS = {c: str(i) for i, c in enumerate("⁰¹²³⁴⁵⁶⁷⁸⁹")}
_CHARS = str.maketrans(
    {
        "ﬀ": "ff",
        "ﬁ": "fi",
        "ﬂ": "fl",
        "ﬃ": "ffi",
        "ﬄ": "ffl",
        "ﬅ": "st",
        "ﬆ": "st",
        "­": None,
        "​": None,
        "﻿": None,
        **dict.fromkeys("‐‑‒–—−", "-"),
        **dict.fromkeys("‘’", "'"),
        **dict.fromkeys("“”", '"'),
    }
)
# A circled mark is a footnote only when attached to something. At a line start it is the note.
_CIRCLED_MARK = re.compile(rf"(?<=[\w)%.])[ \t]*([{CIRCLED}]+)")
# Unicode superscripts are stripped after a number, but 'x10³' is an exponent.
_SUPER_MARK = re.compile(rf"(?<=\d)([{''.join(_SUPERS)}]+)")
_POWER = re.compile(r"(?:[x×*·]\s*|^)10$")


def strip_footnotes(text: str, known: Iterable[str] = ()) -> tuple[str, list[str]]:
    """Remove footnote marks and return them.

    Letters are marks only if listed in `known` (the page's raised marks), because '100 a' or
    '40 c' may be a unit.
    """
    found: list[str] = []

    def circled(match: re.Match) -> str:
        found.extend(match[1])
        return ""

    def raised(match: re.Match) -> str:
        if _POWER.search(match.string[: match.start()].split("\n")[-1][-5:]):
            return match[0]
        found.append("".join(_SUPERS[c] for c in match[1]))
        return ""

    text = _SUPER_MARK.sub(raised, _CIRCLED_MARK.sub(circled, text))
    letters = "".join(re.escape(m) for m in known if len(m) == 1 and m.isalpha())
    if letters:
        pattern = re.compile(rf"(?<=\d)[ \t]?([{letters}])(?!\w)")
        found.extend(pattern.findall(text))
        text = pattern.sub("", text)
    return text, list(dict.fromkeys(found))


def strip_marks(text: str, marks: Iterable[tuple[str, str]]) -> tuple[str, list[str]]:
    """Remove marks given as (word it is attached to, mark), then any found by character."""
    found: list[str] = []
    for word, mark in dict.fromkeys(marks):
        start = r"(?<!\w)" if word[0].isalnum() else ""
        pattern = start + re.escape(word) + r"\s*" + re.escape(mark) + r"(?!\w)"
        text, count = re.subn(pattern, lambda _, w=word: w, text)
        if count:
            found.append(mark)
    text, more = strip_footnotes(text)
    return text, list(dict.fromkeys(found + more))


def normalize_text(text: str) -> str:
    """Fix spaces, line-break hyphens, ligatures, unicode dashes and footnote marks.

    Line breaks stay, because spec headings are found line by line. Only a word split by a hyphen
    is joined, and never with a following heading or list item such as '2.2.1' or 'a.'.
    """
    text = strip_footnotes(text)[0].translate(_CHARS)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"(?<=[a-z])-[ \t]*\n[ \t]*(?=[a-z])(?![a-z]\.)", "", text)
    # '3-\nphase' keeps its hyphen.
    text = re.sub(r"(?<=\w)-[ \t]*\n[ \t]*(?=\w)(?!\w{1,2}\.|PART\b)", "-", text)
    return "\n".join(" ".join(line.split()) for line in text.split("\n"))
