"""Metadata filters."""

from dataclasses import dataclass

from procurement_core.schemas.documents import DocumentType


@dataclass(frozen=True)
class SearchFilter:
    """Fields left as None do not filter."""

    document_ids: frozenset[str] | None = None
    document_type: DocumentType | None = None
    vendor_id: str | None = None
    section_path_prefix: str | None = None
