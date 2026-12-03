"""Page images with evidence highlighted."""

from pathlib import Path

from procurement_core.schemas.common import Evidence


def render_highlight(pdf: Path, page: int, evidence: list[Evidence], output: Path) -> None:
    """Draw evidence boxes on a page and save a PNG."""
    raise NotImplementedError
