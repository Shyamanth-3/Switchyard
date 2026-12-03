"""Database engine from DATABASE_URL."""

from sqlalchemy import Engine


def create_db_engine(database_url: str) -> Engine:
    """Create the SQLAlchemy engine."""
    raise NotImplementedError
