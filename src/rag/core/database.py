"""Synchronous SQLAlchemy 2.x engine and session management for PostgreSQL."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, sessionmaker

from rag.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


def create_db_engine(
    settings: Settings | None = None,
    *,
    database_url: str | URL | None = None,
    pool_pre_ping: bool = True,
    echo: bool = False,
) -> Engine:
    """Initialize a synchronous SQLAlchemy engine for PostgreSQL.

    No database connection is opened during module import; connections are only
    established lazily when the engine is used.

    Args:
        settings: Validated application settings. Loaded on demand if omitted
            and ``database_url`` is not explicitly provided.
        database_url: Optional explicit SQLAlchemy URL override (for example in
            isolated integration tests).
        pool_pre_ping: Whether SQLAlchemy validates pooled connections before use.
        echo: Whether to echo SQL statements to the SQLAlchemy logger.

    Returns:
        A configured SQLAlchemy ``Engine``.
    """
    url: str | URL
    if database_url is not None:
        url = database_url
    else:
        resolved_settings = settings or get_settings()
        url = resolved_settings.database_url
        logger.debug("Creating SQLAlchemy engine for %s", resolved_settings.safe_database_url)

    return create_engine(
        url,
        pool_pre_ping=pool_pre_ping,
        echo=echo,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a session factory bound to the given synchronous engine."""
    return sessionmaker(
        bind=engine,
        class_=Session,
        autoflush=False,
        expire_on_commit=False,
    )


@contextmanager
def session_scope(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """Provide an explicit transactional scope around a series of operations.

    Commits on normal exit, rolls back on any exception, and always closes the
    underlying SQLAlchemy session.
    """
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def check_database_connection(engine: Engine) -> bool:
    """Verify database connectivity by executing ``SELECT 1``."""
    with engine.connect() as connection:
        result = connection.execute(text("SELECT 1")).scalar_one()
    return result == 1
