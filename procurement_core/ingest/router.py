"""Choose a parser by document type and file format (ARCHITECTURE.md section 8.0)."""

from pathlib import Path

import pymupdf

from procurement_core.schemas.common import ErrorCode, Warning
from procurement_core.schemas.documents import DocumentType, ParsedDocument

from . import cache, docling_parser, pdf_parser, tabular, text_input

PARSER_VERSION = f"ingest-6+pymupdf{pymupdf.VersionBind}+docling{docling_parser.DOCLING_VERSION}"
TABULAR = {".csv", ".xlsx"}
FLOW = {".docx", ".html", ".htm"}
TEXT = {".txt"}


class IngestError(Exception):
    """The file cannot be parsed at all. The service turns this into a Failure."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


def parse_document(
    path: Path, document_type: DocumentType
) -> tuple[ParsedDocument, list[Warning], bool]:
    """Parse a file, or load it from the cache. The last value is True on a cache hit."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in TABULAR | FLOW | TEXT | {".pdf"}:
        raise IngestError(ErrorCode.UNSUPPORTED_FORMAT, f"unsupported file type: {suffix or path}")
    try:
        data = path.read_bytes()
    except OSError as error:
        raise IngestError(ErrorCode.RESOURCE_NOT_FOUND, f"cannot open {path.name}") from error

    spec = document_type is DocumentType.SPEC and suffix in FLOW | {".pdf"}
    sha256 = cache.file_sha256(data)
    if suffix in TABULAR:
        version, config = tabular.PARSER_VERSION, tabular.CONFIG_HASH
    elif suffix in TEXT:
        version, config = text_input.PARSER_VERSION, text_input.CONFIG_HASH
    else:
        route = "pymupdf" if suffix == ".pdf" else "docling"
        config = cache.config_hash(
            {"route": route, "spec": spec, "ocr": "low-text pages", "tables": "accurate"}
        )
        version = PARSER_VERSION

    with docling_parser.LOCK:
        if cached := cache.load(sha256, version, config):
            warnings = [pdf_parser.unreadable(p.page) for p in cached.pages if not p.readable]
            return cached, warnings, True
        warnings, complete = [], True
        try:
            if suffix in TABULAR:
                document = tabular.parse_tabular(path)
            elif suffix in TEXT:
                document = text_input.parse_text(data.decode("utf-8-sig", errors="replace"))
                document = document.model_copy(update={"sha256": sha256})
            elif suffix == ".pdf":
                document, warnings, complete = pdf_parser.parse_pdf(
                    path, sha256, spec, version, config
                )
            else:
                document = docling_parser.parse_flow(path, sha256, spec, version, config)
        except Exception as error:
            raise IngestError(
                ErrorCode.PARSE_FAILED, f"{path.name} could not be parsed: {error}"
            ) from error
        # A page that failed for a passing reason is tried again next time.
        if complete:
            cache.save(document)
    return document, warnings, False
