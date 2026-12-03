"""Query expansion from concepts.yaml."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class RelatedTerm:
    term: str
    relation: Literal["equivalent", "related_not_equivalent"]
    source: str


def expand(term: str) -> list[RelatedTerm]:
    """Return curated related terms. Related terms widen search; they never prove a match."""
    raise NotImplementedError
