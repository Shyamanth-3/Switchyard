"""JSONL traces."""

from procurement_core.schemas.common import RunStats


def new_trace_id() -> str:
    """Return a new trace ID."""
    raise NotImplementedError


def record(
    trace_id: str, run_id: str, step: str, stats: RunStats, requests_used: int, from_cache: bool
) -> None:
    """Append one step. Must never log keys or document text."""
    raise NotImplementedError
