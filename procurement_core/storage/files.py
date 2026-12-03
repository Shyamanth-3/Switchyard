"""Local file store."""

from pathlib import Path


def save_original(data: bytes, sha256: str, filename: str) -> Path:
    """Save an original file. Must reject unsafe filenames."""
    raise NotImplementedError


def get_original(sha256: str) -> Path | None:
    """Return the stored file, or None."""
    raise NotImplementedError
