"""Shared pytest fixtures for unit and isolated PostgreSQL integration tests."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import Engine, delete, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from rag.core.config import get_project_root
from rag.core.database import create_db_engine, create_session_factory
from rag.models import (
    Chunk,
    ChunkSet,
    Dataset,
    Document,
    DocumentQualityAssessment,
    DocumentVersion,
    IngestionItem,
    IngestionRun,
    NormalizedBlock,
    ParsedBlock,
    ParsedDocument,
)


@pytest.fixture(scope="session")
def project_root() -> Path:
    """Return the repository root path."""
    return get_project_root()


@pytest.fixture
def write_yaml(tmp_path: Path) -> Callable[[str, Any], Path]:
    """Write a YAML payload to a temporary file and return its path."""

    def _write(filename: str, payload: Any) -> Path:
        target = tmp_path / filename
        target.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
        return target

    return _write


@pytest.fixture(scope="session")
def isolated_test_database_url() -> str:
    """Return an isolated PostgreSQL test database URL or skip integration tests.

    Integration tests require ``RAG_TEST_DATABASE_URL`` to point to a dedicated,
    disposable test database whose name contains ``test`` so destructive schema
    operations never target the development database.
    """
    raw_url = os.environ.get("RAG_TEST_DATABASE_URL", "").strip()
    if not raw_url:
        pytest.skip(
            "Skipping PostgreSQL integration tests: set RAG_TEST_DATABASE_URL to an "
            "isolated disposable PostgreSQL test database."
        )

    parsed_url = make_url(raw_url)
    db_name = (parsed_url.database or "").lower()
    if "test" not in db_name:
        pytest.fail(
            "Refusing to run destructive integration tests against database "
            f"'{parsed_url.database}'. The isolated test database name must contain 'test'."
        )

    dev_db = os.environ.get("POSTGRES_DB", "").strip().lower()
    if dev_db and db_name == dev_db:
        pytest.fail(
            f"Refusing to run integration tests against POSTGRES_DB='{dev_db}'. "
            "Use a separate isolated database in RAG_TEST_DATABASE_URL."
        )

    return raw_url


@pytest.fixture(scope="session")
def alembic_test_config(project_root: Path, isolated_test_database_url: str) -> AlembicConfig:
    """Build an Alembic configuration bound to the isolated PostgreSQL test database."""
    config = AlembicConfig(str(project_root / "alembic.ini"))
    config.set_main_option("script_location", str(project_root / "migrations"))
    config.attributes["database_url"] = isolated_test_database_url
    return config


@pytest.fixture(scope="session")
def migrated_db_engine(
    isolated_test_database_url: str,
    alembic_test_config: AlembicConfig,
) -> Iterator[Engine]:
    """Apply Alembic migrations on the isolated test database and tear down afterward."""
    command.downgrade(alembic_test_config, "base")
    command.upgrade(alembic_test_config, "head")

    engine = create_db_engine(database_url=isolated_test_database_url)
    try:
        yield engine
    finally:
        engine.dispose()
        command.downgrade(alembic_test_config, "base")


@pytest.fixture(scope="session")
def db_session_factory(migrated_db_engine: Engine) -> sessionmaker[Session]:
    """Return a session factory connected to the migrated isolated test database."""
    return create_session_factory(migrated_db_engine)


@pytest.fixture
def db_session(db_session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """Yield a clean database session and clear test rows after each test."""
    session = db_session_factory()
    try:
        yield session
    finally:
        session.rollback()
        session.execute(delete(Chunk))
        session.execute(delete(ChunkSet))
        session.execute(update(DocumentQualityAssessment).values(parent_assessment_id=None))
        session.execute(delete(DocumentQualityAssessment))
        session.execute(delete(NormalizedBlock))
        session.execute(delete(ParsedBlock))
        session.execute(delete(ParsedDocument))
        session.execute(delete(IngestionItem))
        session.execute(delete(IngestionRun))
        session.execute(delete(DocumentVersion))
        session.execute(delete(Document))
        session.execute(delete(Dataset))
        session.commit()
        session.close()
