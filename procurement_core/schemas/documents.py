"""Documents and their parsed contents."""

from datetime import datetime
from enum import StrEnum

from pydantic import Field, model_validator

from .common import BBox, NonEmptyStr, PageNumber, StrictModel


class DocumentType(StrEnum):
    SPEC = "spec"
    SUBMITTAL = "submittal"
    BID = "bid"
    SCHEDULE = "schedule"
    OTHER = "other"


class Project(StrictModel):
    project_id: NonEmptyStr
    name: NonEmptyStr
    created_at: datetime


class DocumentRecord(StrictModel):
    document_id: NonEmptyStr
    project_id: NonEmptyStr
    vendor_id: str | None = None
    document_type: DocumentType
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    filename: NonEmptyStr
    version: int = Field(default=1, ge=1)
    revision_label: str | None = None
    supersedes_document_id: str | None = None
    page_count: int = Field(ge=0)
    parser_version: NonEmptyStr
    ingested_at: datetime

    @model_validator(mode="after")
    def _not_self_superseding(self):
        if self.supersedes_document_id == self.document_id:
            raise ValueError("a document cannot supersede itself")
        return self


class TextBlock(StrictModel):
    block_id: NonEmptyStr
    page: PageNumber
    text: str
    bbox: BBox | None = None
    section_path: str | None = None
    label: str | None = Field(default=None, description="heading, paragraph, footnote...")


class TableCell(StrictModel):
    row: int = Field(ge=0)
    col: int = Field(ge=0)
    row_span: int = Field(default=1, ge=1)
    col_span: int = Field(default=1, ge=1)
    text: str
    is_header: bool = False
    bbox: BBox | None = None


class ParsedTable(StrictModel):
    table_id: NonEmptyStr
    page: PageNumber
    cells: list[TableCell]
    bbox: BBox | None = None
    section_path: str | None = None
    caption: str | None = None
    sheet: str | None = None
    continues_table_id: str | None = Field(
        default=None, description="Earlier table this one continues across a page break"
    )


class ParsedPage(StrictModel):
    page: PageNumber
    normalized_text: str
    width: float | None = Field(default=None, gt=0)
    height: float | None = Field(default=None, gt=0)
    used_ocr: bool = False
    readable: bool = True
    blocks: list[TextBlock] = Field(default_factory=list)
    tables: list[ParsedTable] = Field(default_factory=list)


class ParsedDocument(StrictModel):
    """Shared across projects, so it is keyed by file hash and has no document ID."""

    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    parser_version: NonEmptyStr
    parser_config_hash: NonEmptyStr
    pages: list[ParsedPage]


class IngestItem(StrictModel):
    """One input: exactly one of `path` or `text`."""

    path: str | None = None
    text: str | None = None
    filename: str | None = None
    document_type: DocumentType
    vendor_id: str | None = None
    revision_label: str | None = None
    supersedes_document_id: str | None = None

    @model_validator(mode="after")
    def _one_source(self):
        if bool(self.path) == bool(self.text):
            raise ValueError("provide exactly one of path or text")
        return self


class IngestResult(StrictModel):
    documents: list[DocumentRecord]
    cached_document_ids: list[str] = Field(default_factory=list)
