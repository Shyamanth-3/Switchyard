"""BM25 search over parsed chunks."""

import re
from dataclasses import dataclass, replace

from rank_bm25 import BM25Plus

from procurement_core.ingest.normalize import normalize_text
from procurement_core.ingest.tables import column_headers
from procurement_core.retrieval.concepts import expand
from procurement_core.retrieval.filters import SearchFilter
from procurement_core.schemas.common import BBox, ParagraphRef, TableRef
from procurement_core.schemas.documents import (
    DocumentRecord,
    ParsedDocument,
    ParsedTable,
    TextBlock,
)

RELATED_WEIGHT = 0.5  # a related term counts half as much as the words asked for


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


@dataclass(frozen=True)
class _Chunk:
    record: DocumentRecord
    hit: SearchHit
    tokens: list[str]


def tokenize(text: str) -> list[str]:
    text = re.sub(r"(?<=\d),(?=\d{3})", "", normalize_text(text).lower())  # 65,000 -> 65000
    text = re.sub(r"(?<![\w.])(\d+(?:\.\d+)?)(?=[a-z])", r"\1 ", text)  # 65ka -> 65 ka
    words = re.findall(r"[a-z0-9]+(?:\.[0-9]+)*", text)
    return [w[:-1] if len(w) > 3 and w.endswith("s") and w[-2] != "s" else w for w in words]


class BM25Index:
    """Index for one request's documents."""

    def __init__(self, documents: list[tuple[DocumentRecord, ParsedDocument]]) -> None:
        self._chunks: list[_Chunk] = []
        for record, doc in documents:
            for page in doc.pages:
                for block in page.blocks:
                    self._add_block(record, block, page.page)
                for table in page.tables:
                    self._add_table(record, table, page.page)
                if not page.blocks and not page.tables:
                    hit = SearchHit(record.document_id, page.normalized_text, 0, page.page)
                    self._add(record, hit)
            for block in doc.blocks:
                self._add_block(record, block, block.page)
            for table in doc.tables:
                self._add_table(record, table, table.page)

    def _add(self, record: DocumentRecord, hit: SearchHit, extra: str = "") -> None:
        if tokens := tokenize(f"{extra} {hit.text}"):
            self._chunks.append(_Chunk(record, hit, tokens))

    def _add_block(self, record: DocumentRecord, block: TextBlock, page: int | None) -> None:
        ref = None
        if block.paragraph_index is not None:
            ref = ParagraphRef(
                section_number=block.section_number, paragraph_index=block.paragraph_index
            )
        path = block.section_path or block.section_number
        self._add(
            record,
            SearchHit(record.document_id, block.text, 0, page, ref, path, block.bbox),
            extra=block.section_path or "",
        )

    def _add_table(self, record: DocumentRecord, table: ParsedTable, page: int | None) -> None:
        """One chunk per row. Headers and caption help search but stay out of the quoted text."""
        cells = sorted(table.cells, key=lambda c: (c.row, c.col))
        header = " ".join(c.text for c in cells if c.is_header)
        columns = sorted({c.col for c in cells})
        headers = [h for col in columns for h in column_headers(table, col)]
        extra = f"{table.section_path or ''} {table.caption or ''} {header}"
        for row in sorted({r for c in cells for r in range(c.row, c.row + c.row_span)}):
            text = " ".join(c.text for c in cells if c.row <= row < c.row + c.row_span)
            ref = TableRef(
                table_id=table.table_id,
                row=row,
                sheet=table.sheet,
                column_headers=headers,
                pages=[n for n in [page] if n],
            )
            hit = SearchHit(
                record.document_id, text, 0, page, None, table.section_path, table.bbox, ref
            )
            self._add(record, hit, extra)

    def search(
        self, query: str, filters: SearchFilter | None = None, top_k: int = 8
    ) -> list[SearchHit]:
        """Return the best matches, highest score first."""
        f = filters or SearchFilter()
        chunks = [c for c in self._chunks if f.matches(c.record, c.hit.section_path)]
        weights = dict.fromkeys(tokenize(query), 1.0)
        for related in expand(query):
            weight = 1.0 if related.relation == "equivalent" else RELATED_WEIGHT
            for token in tokenize(related.term):
                weights[token] = max(weights.get(token, 0), weight)
        # BM25Plus, not Okapi: Okapi scores a word found in half the chunks as 0.
        # ponytail: rebuilt per search so word rarity reflects the filter; cache by filter if slow
        if not chunks or not weights:
            return []
        bm25 = BM25Plus([c.tokens for c in chunks])
        total = sum(w * bm25.get_scores([token]) for token, w in weights.items())
        hits = [
            replace(c.hit, score=float(score))
            for c, score in zip(chunks, total, strict=True)
            if weights.keys() & set(c.tokens)
        ]
        return sorted(hits, key=lambda h: -h.score)[:top_k]
