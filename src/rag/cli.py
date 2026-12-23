"""Command-line interface for the Modular RAG foundation."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from rag.core.config import DatasetPipelineConfig, get_settings, load_dataset_config
from rag.core.database import check_database_connection, create_db_engine
from rag.core.logging import configure_logging
from rag.ingestion.pipeline import IngestionPipeline
from rag.ingestion.schemas import IngestionRunStatus

logger = logging.getLogger(__name__)

app = typer.Typer(
    name="rag",
    help="Modular RAG pipeline CLI for configuration validation, database checks, and ingestion.",
    no_args_is_help=True,
)


def _load_and_validate_config(config_path: Path) -> DatasetPipelineConfig:
    """Load dataset YAML, exiting cleanly on error."""
    try:
        pipeline_config = load_dataset_config(config_path)
    except (FileNotFoundError, ValueError, ValidationError) as exc:
        typer.secho(f"Configuration validation failed: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    return pipeline_config


@app.command("validate-config")
def validate_config(
    config: Annotated[
        Path,
        typer.Option(
            "--config",
            "-c",
            help="Path to the dataset YAML configuration file.",
        ),
    ],
) -> None:
    """Validate a dataset YAML configuration independently of PostgreSQL."""
    pipeline_config = _load_and_validate_config(config)

    typer.secho("Configuration is valid.", fg=typer.colors.GREEN)
    typer.echo(f"Dataset ID:       {pipeline_config.dataset.id}")
    typer.echo(f"Source Path:      {pipeline_config.source.path}")
    typer.echo(f"Raw Storage Path: {pipeline_config.storage.raw_path}")


@app.command("db-check")
def db_check() -> None:
    """Verify PostgreSQL connectivity using validated environment settings."""
    try:
        settings = get_settings()
    except ValidationError as exc:
        typer.secho(
            "Database configuration is invalid or incomplete. "
            "Check your environment variables or .env file.",
            fg=typer.colors.RED,
            err=True,
        )
        for error in exc.errors():
            location = ".".join(str(part) for part in error["loc"])
            typer.secho(f"  - {location}: {error['msg']}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    configure_logging(settings.log_level)
    logger.info("Checking PostgreSQL connection for %s", settings.safe_database_url)

    engine = create_db_engine(settings=settings)
    try:
        is_connected = check_database_connection(engine)
    except SQLAlchemyError as exc:
        logger.error("PostgreSQL health check failed for %s", settings.safe_database_url)
        typer.secho(
            f"Database connection failed ({settings.safe_database_url}): {type(exc).__name__}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1) from exc
    finally:
        engine.dispose()

    if not is_connected:
        typer.secho(
            f"Database health check returned an unexpected result ({settings.safe_database_url}).",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=1)

    typer.secho(
        f"Database connection succeeded ({settings.safe_database_url}).",
        fg=typer.colors.GREEN,
    )


@app.command("ingest")
def ingest(
    config: Annotated[
        Path,
        typer.Option(
            "--config",
            "-c",
            help="Path to the dataset YAML configuration file.",
        ),
    ],
    file: Annotated[
        Path | None,
        typer.Option("--file", help="Import one file inside the configured source directory."),
    ] = None,
) -> None:
    """Sync a dataset folder or import a single file."""
    pipeline_config = _load_and_validate_config(config)
    try:
        settings = get_settings()
    except ValidationError as exc:
        typer.secho(
            "Database configuration is invalid or incomplete.", fg=typer.colors.RED, err=True
        )
        raise typer.Exit(code=1) from exc
    configure_logging(settings.log_level)
    engine = create_db_engine(settings=settings)
    try:
        pipeline = IngestionPipeline(pipeline_config, engine)
        dataset_id = pipeline_config.dataset.id
        report = (
            pipeline.sync_folder(dataset_id)
            if file is None
            else pipeline.ingest_file(dataset_id, file)
        )
    except (OSError, ValueError, SQLAlchemyError) as exc:
        reason = (
            type(exc).__name__ if isinstance(exc, (ValidationError, SQLAlchemyError)) else str(exc)
        )
        typer.secho(f"Ingestion failed: {reason}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    finally:
        engine.dispose()

    typer.echo(report.model_dump_json())
    if report.status != IngestionRunStatus.COMPLETED:
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
