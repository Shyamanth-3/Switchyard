"""Decide a numeric limit's direction by rule. The LLM's choice is only a last resort."""

import re

from procurement_core.schemas.requirements import Comparator

_MAXIMUM = re.compile(
    r"\bmaximum\b|\bnot (to )?exceed(ing)?\b|\b(no|not) (more|greater) than\b|\bat most\b", re.I
)
_MINIMUM = re.compile(r"\bminimum\b|\b(no|not) less than\b|\bat least\b", re.I)
_EQUAL = re.compile(r"\bnominal\b|\bexactly\b|±|\+/-", re.I)
_RATING = re.compile(
    r"short[- ]?circuit|interrupting|withstand|\bsccr\b|continuous[- ]current|voltage rating"
    r"|rated voltage",
    re.I,
)


def decide(
    quote: str, names: list[str], low: float | None, high: float | None, proposed: Comparator | None
) -> tuple[Comparator | None, str, bool]:
    """Return the comparator, the rule that chose it, and whether a human must confirm it.

    `names` are the quantity's own names, so another rating in the same quote is not used.
    """
    said = [
        c
        for c, pattern in (
            (Comparator.MINIMUM, _MINIMUM),
            (Comparator.MAXIMUM, _MAXIMUM),
            (Comparator.EQUAL, _EQUAL),
        )
        if pattern.search(quote)
    ]
    if proposed is Comparator.RANGE and low is not None and high is not None and low < high:
        if re.search(r"\bto\b|\bbetween\b|\d\s*-\s*\d|\brange\b", quote, re.I):
            return Comparator.RANGE, "stated_range", False
    if len(said) == 1:
        return said[0], f"quote_says_{said[0].value}", False
    if len(said) > 1:
        return proposed, "conflicting_words_llm_choice", True
    for name in names:
        # The name must be in the quote, so the LLM cannot turn a size into a rating.
        if (m := _RATING.search(name)) and m[0].lower() in quote.lower():
            return Comparator.MINIMUM, "rating_default_minimum", False
    return proposed, "no_rule_llm_choice", True


def tolerance_pct(quote: str) -> float | None:
    m = re.search(r"(?:±|\+/-)\s*(\d+(?:\.\d+)?)\s*(?:%|percent)", quote, re.I)
    return float(m[1]) if m else None
