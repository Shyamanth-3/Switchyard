"""JSONL traces: one file per run, one line per LLM step."""

import json
import re
import uuid
from datetime import UTC, datetime
from threading import Lock

from procurement_core.config import get_settings
from procurement_core.schemas.common import RunStats

_lock = Lock()


def new_trace_id() -> str:
    """Return a new trace ID."""
    return uuid.uuid4().hex


def record(
    trace_id: str,
    run_id: str,
    step: str,
    stats: RunStats,
    requests_used: int,
    from_cache: bool,
    error_code: str | None = None,
    model_answered: str | None = None,
    models_skipped: list[str] | None = None,
    waited_seconds: float = 0,
    rules: dict[str, str] | None = None,
) -> None:
    """Append one step. Must never log keys or document text.

    `rules` maps a result ID to the code rule that decided it.
    """
    line = {
        "time": datetime.now(UTC).isoformat(),
        "trace_id": trace_id,
        "run_id": run_id,
        "tool": step,
        **stats.model_dump(),
        "requests_used": requests_used,
        "from_cache": from_cache,
        "waited_seconds": waited_seconds,  # part of latency spent on pacing and backoff
        "error_code": error_code,
        "model_answered": model_answered,
        "models_skipped": models_skipped or [],  # no key for that provider
    }
    if rules is not None:
        line["rules"] = rules
    folder = get_settings().traces_dir
    name = re.sub(r"[^\w-]", "_", run_id)  # a run ID must not choose the folder
    with _lock:
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / f"{name}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
