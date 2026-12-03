"""Business tables (ARCHITECTURE.md section 6). Defined by lane CX-3."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for every business table."""
