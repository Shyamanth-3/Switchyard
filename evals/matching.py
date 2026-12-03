"""Match extracted requirements to the answer key. Rules are in docs/DATASET.md."""

import re
from math import inf, isclose

from procurement_core.ingest.normalize import normalize_text
from procurement_core.schemas.requirements import Requirement

MIN_OVERLAP = 0.6
_UNITS = {
    name: (dimension, factor)
    for dimension, factor, names in [
        ("current", 1, "a amp amps ampere amperes aic"),
        ("current", 1000, "ka kaic kiloamp kiloamps kiloampere kiloamperes"),
        ("voltage", 1, "v volt volts"),
        ("voltage", 1000, "kv kilovolt kilovolts"),
        ("time", 1, "s sec second seconds"),
        ("frequency", 1, "hz hertz"),
    ]
    for name in names.split()
}
_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")


def normalize_quote(text: str) -> str:
    """Lowercase, unify characters, and drop thousands commas."""
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", normalize_text(text).lower())


def tokens(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?|[^\W\d_]+", normalize_quote(text)))


def overlap(left: str, right: str) -> float:
    a, b = tokens(left), tokens(right)
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def _unit(word: str) -> tuple[str, float]:
    return _UNITS.get(word, (word, 1))


def has_value(quote: str, number: float, unit: str | None) -> bool:
    """Find the number with its unit, allowing up to three words between them."""
    text = normalize_quote(quote)
    dimension, factor = _unit((unit or "").strip().lower())
    for match in _NUMBER.finditer(text):
        found = float(match[0])
        if not dimension:
            if isclose(found, number):
                return True
            continue
        following = re.split(r"\d", text[match.end() :], maxsplit=1)[0]
        for word in re.findall(r"[^\W\d_]+|[%°]+", following)[:4]:
            if word in _UNITS or word == dimension:
                word_dimension, word_factor = _unit(word)
                if word_dimension == dimension and isclose(found * word_factor, number * factor):
                    return True
                break
    return False


def _value_found(key: Requirement, quote: str) -> bool:
    if key.value is None:
        return True
    numbers = {n for n in (key.value.value_min, key.value.value_max) if n is not None}
    return all(has_value(quote, n, key.value.unit) for n in numbers)


def match_requirements(keys: list[Requirement], extracted: list[Requirement]) -> dict[int, str]:
    """Return {extracted index: key ID}, at most one each, best overlap first."""
    pairs = []
    for index, item in enumerate(extracted):
        for key in keys:
            rid, key_id = item.requirement_id, key.requirement_id
            exact = rid == key_id
            if not exact and not rid.startswith(key_id + "-"):
                continue
            score = overlap(key.evidence.quote, item.evidence.quote)
            if score < MIN_OVERLAP or not _value_found(key, item.evidence.quote):
                continue
            part = re.match(r"\d+(?=-|$)", rid[len(key_id) + 1 :])
            order = int(part[0]) if part else inf
            pairs.append((-score, not exact, order, rid, index, key_id))
    matches, used = {}, set()
    for *_, index, key_id in sorted(pairs):
        if index not in matches and key_id not in used:
            matches[index] = key_id
            used.add(key_id)
    return matches
