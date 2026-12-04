"""Local JSON run results, published with an atomic rename."""

import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import BaseModel


def json_path(directory: Path, key: str) -> Path | None:
    if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", key):
        return directory / f"{key}.json"
    return None


def write_json(path: Path, item: BaseModel) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
    try:
        temp.write_text(item.model_dump_json(), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class RunStore:
    def __init__(self, directory: Path = Path("data/runs")) -> None:
        self.directory = directory

    def save(self, result: BaseModel, run_id: str) -> None:
        path = json_path(self.directory, run_id)
        if path is None:
            raise ValueError("Invalid run ID")
        write_json(path, result)

    def read(self, run_id: str) -> bytes | None:
        path = json_path(self.directory, run_id)
        if path is not None and path.is_file():
            return path.read_bytes()
        return None

    def records(self):
        for path in self.directory.glob("*.json"):
            yield path.read_bytes()
