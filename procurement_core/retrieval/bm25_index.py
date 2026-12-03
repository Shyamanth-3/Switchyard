"""BM25 search over parsed chunks."""

from dataclasses import dataclass

from procurement_core.retrieval.filters import SearchFilter
from procurement_core.schemas.common import BBox, ParagraphRef, TableRef
from procurement_core.schemas.documents import DocumentRecord, ParsedDocument


@dataclass(frozen=True)
class SearchHit:
    document_id: str
    text: str
    score: float
    page: int | None = None
    paragraph_ref: ParagraphRef | None = None
    section_path: str | None = None
    bbox: BBox | None = None
    table_ref: TableRef | None = None


class BM25Index:
    """Index for one request's documents."""

    def __init__(self, documents: list[tuple[DocumentRecord, ParsedDocument]]) -> None:
        raise NotImplementedError

    def search(
        self, query: str, filters: SearchFilter | None = None, top_k: int = 8
    ) -> list[SearchHit]:
        """Return the best matches, highest score first."""
        raise NotImplementedError
