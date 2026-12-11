"""Engine / session helpers."""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from sop.config import Settings, require_database_url


def make_engine(settings: Settings) -> Engine:
    return create_engine(require_database_url(settings), pool_pre_ping=True, pool_size=5, max_overflow=5)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """FastAPI dependency: one session per request, rolled back on error."""

    session = factory()
    try:
        yield session
    finally:
        session.close()
