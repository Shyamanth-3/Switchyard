"""Metadata filters."""

from dataclasses import dataclass

from procurement_core.schemas.documents import DocumentRecord, DocumentType


@dataclass(frozen=True)
class SearchFilter:
    """Fields left as None do not filter."""

    document_ids: frozenset[str] | None = None
    document_type: DocumentType | None = None
    vendor_id: str | None = None
    section_path_prefix: str | None = None

    def matches(self, record: DocumentRecord, section_path: str | None) -> bool:
        if self.document_ids is not None and record.document_id not in self.document_ids:
            return False
        if self.document_type is not None and record.document_type != self.document_type:
            return False
        if self.vendor_id is not None and record.vendor_id != self.vendor_id:
            return False
        prefix = self.section_path_prefix
        if prefix is None:
            return True
        path = section_path or ""
        # "2.2" matches "2.2.1" but not "2.20".
        return path.startswith(prefix) and not path[len(prefix) : len(prefix) + 1].isalnum()
