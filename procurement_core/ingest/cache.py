"""Parse cache keyed by (sha256, parser_version, parser_config_hash)."""

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from procurement_core.config import get_settings
from procurement_core.schemas.documents import ParsedDocument, ParsedPage

M = TypeVar("M", bound=BaseModel)


def file_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def config_hash(config: dict) -> str:
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:16]


def _file(*key: str) -> Path:
    # Hashed as one JSON list: short file names, and no two keys can run together.
    name = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    return get_settings().cache_dir / "parse" / f"{name}.json"


def _read(model: type[M], path: Path) -> M | None:
    try:
        return model.model_validate_json(path.read_bytes())
    except (OSError, ValidationError):
        return None  # missing, damaged or written by an older schema: parse again


def _write(item: BaseModel, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent)
    with os.fdopen(handle, "w", encoding="utf-8") as file:
        file.write(item.model_dump_json())
    os.replace(temp, path)


def load(sha256: str, parser_version: str, parser_config_hash: str) -> ParsedDocument | None:
    """Return the cached parse, or None."""
    return _read(ParsedDocument, _file(sha256, parser_version, parser_config_hash))


def save(document: ParsedDocument) -> None:
    """Store a parse under its own key fields."""
    key = (document.sha256, document.parser_version, document.parser_config_hash)
    _write(document, _file(*key))


def load_page(sha256: str, page: int, parser_config: str) -> ParsedPage | None:
    """Return one cached second-opinion page, or None."""
    return _read(ParsedPage, _file("page", sha256, str(page), parser_config))


def save_page(sha256: str, page: ParsedPage, parser_config: str) -> None:
    _write(page, _file("page", sha256, str(page.page), parser_config))
