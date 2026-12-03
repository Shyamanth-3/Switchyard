"""Query expansion from concepts.yaml."""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml

from procurement_core.schemas.common import NonEmptyStr, StrictModel

CONCEPTS_FILE = Path(__file__).with_name("concepts.yaml")


class Concept(StrictModel):
    term: NonEmptyStr
    related_term: NonEmptyStr
    relation: Literal["equivalent", "related_not_equivalent"]
    source: NonEmptyStr


class ConceptFile(StrictModel):
    concepts: list[Concept]


@dataclass(frozen=True)
class RelatedTerm:
    term: str
    relation: Literal["equivalent", "related_not_equivalent"]
    source: str


@lru_cache
def load(path: Path = CONCEPTS_FILE) -> list[Concept]:
    return ConceptFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8"))).concepts


def _key(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def expand(term: str) -> list[RelatedTerm]:
    """Return curated related terms. Related terms widen search; they never prove a match.

    Matches any curated name that appears as whole words in `term`, so a full query works too.
    """
    text = f" {_key(term)} "
    out: list[RelatedTerm] = []
    for c in load():
        for name, other in ((c.term, c.related_term), (c.related_term, c.term)):
            if f" {_key(name)} " in text and f" {_key(other)} " not in text:
                out.append(RelatedTerm(other, c.relation, c.source))
    return out
