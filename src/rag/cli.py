"""Command-line interface for the Modular RAG foundation."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

import typer
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from rag.core.config import (
    DEFAULT_IMAGE_PROCESSING_MODE,
    DatasetPipelineConfig,
    ImageProcessingMode,
    NormalizationConfig,
    ParsingConfig,
    Settings,
    get_settings,
    get_vlm_settings,
    load_dataset_config,
)
from rag.core.database import check_database_connection, create_db_engine
from rag.core.logging import configure_logging
from rag.ingestion.pipeline import IngestionPipeline
from rag.ingestion.schemas import IngestionRunStatus
from rag.parsing.schemas import ParseStatus, QualityDecision, VisualStatus

logger = logging.getLogger(__name__)

app = typer.Typer(
    name="rag",
    help=(
        "Modular RAG pipeline CLI for configuration validation, database checks, "
        "ingestion, and preparation."
    ),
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


def _load_database_settings() -> Settings:
    """Load infrastructure settings, exiting cleanly when incomplete."""
    try:
        return get_settings()
    except ValidationError as exc:
        typer.secho(
            "Database configuration is invalid or incomplete.", fg=typer.colors.RED, err=True
        )
        raise typer.Exit(code=1) from exc


def _format_cli_error(exc: Exception) -> str:
    """Return a safe error summary without exposing internal DB or validation details."""
    if isinstance(exc, (ValidationError, SQLAlchemyError)):
        return type(exc).__name__
    return str(exc)


def _validation_summary(exc: ValidationError) -> str:
    """Summarize validation failures by field and message, never echoing input values."""
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}" for error in exc.errors()
    )


def _override_parsing(
    pipeline_config: DatasetPipelineConfig,
    *,
    image_mode: ImageProcessingMode | None,
    vlm_model: str | None,
    vlm_url: str | None,
    allow_remote: bool | None,
) -> None:
    """Apply CLI overrides to the parsing section and re-validate it."""
    updates: dict[str, Any] = {}
    if image_mode is not None:
        updates["image_mode"] = image_mode
    if vlm_model is not None:
        updates["vlm_model"] = vlm_model
    if vlm_url is not None:
        updates["vlm_api_url"] = vlm_url
    if allow_remote is not None:
        updates["enable_remote_services"] = allow_remote
    if not updates:
        return
    try:
        pipeline_config.parsing = ParsingConfig.model_validate(
            {**dict(pipeline_config.parsing), **updates}
        )
    except ValidationError as exc:
        typer.secho(
            f"Invalid parsing options: {_validation_summary(exc)}", fg=typer.colors.RED, err=True
        )
        raise typer.Exit(code=1) from exc


_VLM_MODEL_OPTION = typer.Option("--vlm-model", help="Override the VLM model name.")
_VLM_URL_OPTION = typer.Option(
    "--vlm-url", help="Override the OpenAI-compatible chat completions URL."
)
_ALLOW_REMOTE_OPTION = typer.Option(
    "--allow-remote/--no-allow-remote",
    help="Permit sending embedded images to a non-loopback VLM endpoint (NFR-03).",
)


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
    settings = _load_database_settings()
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
        typer.secho(f"Ingestion failed: {_format_cli_error(exc)}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    finally:
        engine.dispose()

    typer.echo(report.model_dump_json())
    if report.status != IngestionRunStatus.COMPLETED:
        raise typer.Exit(code=1)


@app.command("parse")
def parse(
    file: Annotated[Path, typer.Argument(help="Document to parse (PDF, DOCX, Markdown or TXT).")],
    out: Annotated[
        Path,
        typer.Option("--out", "-o", help="Output directory for hasil.md and hasil.json."),
    ] = Path("data/parsed/preview"),
    image_mode: Annotated[
        ImageProcessingMode,
        typer.Option("--image-mode", help="Embedded image strategy: none, ocr or vlm."),
    ] = DEFAULT_IMAGE_PROCESSING_MODE,
    vlm_model: Annotated[str | None, _VLM_MODEL_OPTION] = None,
    vlm_url: Annotated[str | None, _VLM_URL_OPTION] = None,
    allow_remote: Annotated[bool, _ALLOW_REMOTE_OPTION] = False,
    no_cache: Annotated[
        bool,
        typer.Option("--no-cache", help="Do not reuse or write the per-image VLM cache."),
    ] = False,
) -> None:
    """Parse one file without a database and write hasil.md and hasil.json for inspection."""
    if not file.is_file():
        typer.secho("Input file not found.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    try:
        vlm_settings = get_vlm_settings()
        overrides: dict[str, Any] = {
            "image_mode": image_mode,
            "enable_remote_services": allow_remote,
        }
        if vlm_model is not None:
            overrides["vlm_model"] = vlm_model
        if vlm_url is not None:
            overrides["vlm_api_url"] = vlm_url
        parsing_config = ParsingConfig.model_validate(overrides)
    except ValidationError as exc:
        typer.secho(
            f"Invalid parsing options: {_validation_summary(exc)}", fg=typer.colors.RED, err=True
        )
        raise typer.Exit(code=1) from exc

    configure_logging()
    from rag.parsing.normalization import normalize_blocks
    from rag.parsing.parser import parse_document
    from rag.parsing.preview import render_markdown
    from rag.parsing.quality import assess_document_quality

    cache_dir = out / "cache" if image_mode == ImageProcessingMode.VLM and not no_cache else None
    normalization = NormalizationConfig()
    try:
        parsed = parse_document(
            file,
            config=parsing_config,
            vlm_api_key=vlm_settings.vlm_api_key,
            vlm_cache_dir=cache_dir,
        )
        normalized = normalize_blocks(parsed.blocks, config=normalization)
        assessment = assess_document_quality(parsed, normalized, config=normalization)
        out.mkdir(parents=True, exist_ok=True)
        (out / "hasil.md").write_text(render_markdown(normalized), encoding="utf-8")
        (out / "hasil.json").write_text(
            json.dumps(
                {
                    "parsed_document": parsed.model_dump(mode="json"),
                    "normalized_blocks": [block.model_dump(mode="json") for block in normalized],
                    "quality": assessment.model_dump(mode="json"),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except (OSError, ValueError) as exc:
        typer.secho(f"Parsing failed: {_format_cli_error(exc)}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc

    statuses = [block.visual_status for block in parsed.blocks]
    summary = {
        "file": file.name,
        "image_mode": image_mode.value,
        "parse_status": parsed.status.value,
        "quality_decision": assessment.decision.value,
        "block_count": len(parsed.blocks),
        "visual_limitations": len(parsed.visual_limitations),
        "vlm_extracted": statuses.count(VisualStatus.VLM_EXTRACTED),
        "vlm_empty": statuses.count(VisualStatus.VLM_EMPTY),
        "vlm_failed": statuses.count(VisualStatus.VLM_FAILED),
        "vlm_cached": sum(1 for block in parsed.blocks if block.metadata.get("vlm_cached")),
        "error_message": parsed.error_message,
        "output_dir": str(out),
    }
    typer.echo(json.dumps(summary, ensure_ascii=False))
    if parsed.status == ParseStatus.FAILED or assessment.decision == QualityDecision.FAILED:
        raise typer.Exit(code=1)


@app.command("prepare")
def prepare(
    config: Annotated[
        Path,
        typer.Option(
            "--config",
            "-c",
            help="Path to the dataset YAML configuration file.",
        ),
    ],
    version_id: Annotated[
        UUID | None,
        typer.Option(
            "--version-id",
            help="Prepare one active document version by UUID.",
        ),
    ] = None,
    image_mode: Annotated[
        ImageProcessingMode | None,
        typer.Option(
            "--image-mode",
            help="Override configured parsing image mode (e.g. none, ocr or vlm).",
        ),
    ] = None,
    vlm_model: Annotated[str | None, _VLM_MODEL_OPTION] = None,
    vlm_url: Annotated[str | None, _VLM_URL_OPTION] = None,
    allow_remote: Annotated[bool | None, _ALLOW_REMOTE_OPTION] = None,
) -> None:
    """Parse, normalize, and quality-gate active document versions for a dataset."""
    pipeline_config = _load_and_validate_config(config)
    _override_parsing(
        pipeline_config,
        image_mode=image_mode,
        vlm_model=vlm_model,
        vlm_url=vlm_url,
        allow_remote=allow_remote,
    )
    settings = _load_database_settings()
    configure_logging(settings.log_level)
    engine = create_db_engine(settings=settings)
    try:
        from rag.parsing.pipeline import PreparationPipeline

        pipeline = PreparationPipeline(pipeline_config, engine, vlm_api_key=settings.vlm_api_key)
        report = pipeline.prepare_dataset(
            pipeline_config.dataset.id,
            version_id=version_id,
        )
    except (OSError, ValueError, SQLAlchemyError) as exc:
        typer.secho(f"Preparation failed: {_format_cli_error(exc)}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    finally:
        engine.dispose()

    typer.echo(report.model_dump_json())
    if report.failed > 0:
        raise typer.Exit(code=1)


@app.command("chunk")
def chunk(
    config: Annotated[Path, typer.Option("--config", "-c", help="Dataset YAML configuration.")],
    version_id: Annotated[
        UUID | None, typer.Option("--version-id", help="Chunk one eligible document version.")
    ] = None,
) -> None:
    """Build chunk sets from stored normalized results that passed the quality gate."""
    pipeline_config = _load_and_validate_config(config)
    if pipeline_config.chunking is None:
        typer.secho("A chunking section is required.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    settings = _load_database_settings()
    configure_logging(settings.log_level)
    engine = create_db_engine(settings=settings)
    try:
        from rag.chunking.pipeline import chunk_dataset

        report = chunk_dataset(pipeline_config, engine, version_id=version_id)
    except (OSError, ValueError, SQLAlchemyError) as exc:
        typer.secho(f"Chunking failed: {_format_cli_error(exc)}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    finally:
        engine.dispose()
    typer.echo(json.dumps(report, ensure_ascii=False))
    if not report["chunk_count"]:
        typer.secho("No chunks available for this selection.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)
    if report["failed"]:
        raise typer.Exit(code=1)


@app.command("revalidate")
def revalidate(
    config: Annotated[
        Path,
        typer.Option(
            "--config",
            "-c",
            help="Path to the dataset YAML configuration file.",
        ),
    ],
    version_id: Annotated[
        UUID,
        typer.Option(
            "--version-id",
            help="Active document version UUID to revalidate.",
        ),
    ],
    reason: Annotated[
        str,
        typer.Option(
            "--reason",
            help="Audit reason recorded on the new quality assessment.",
        ),
    ],
    approve_review: Annotated[
        bool,
        typer.Option(
            "--approve-review/--no-approve-review",
            help="Approve a REVIEW document to PASS when no ERROR findings exist.",
        ),
    ] = False,
    image_mode: Annotated[
        ImageProcessingMode | None,
        typer.Option(
            "--image-mode",
            help="Override configured parsing image mode (e.g. none, ocr or vlm).",
        ),
    ] = None,
    vlm_model: Annotated[str | None, _VLM_MODEL_OPTION] = None,
    vlm_url: Annotated[str | None, _VLM_URL_OPTION] = None,
    allow_remote: Annotated[bool | None, _ALLOW_REMOTE_OPTION] = None,
) -> None:
    """Rerun quality assessment on a prepared document version."""
    pipeline_config = _load_and_validate_config(config)
    _override_parsing(
        pipeline_config,
        image_mode=image_mode,
        vlm_model=vlm_model,
        vlm_url=vlm_url,
        allow_remote=allow_remote,
    )
    settings = _load_database_settings()
    configure_logging(settings.log_level)
    engine = create_db_engine(settings=settings)
    try:
        from rag.parsing.pipeline import PreparationPipeline

        pipeline = PreparationPipeline(pipeline_config, engine, vlm_api_key=settings.vlm_api_key)
        result = pipeline.revalidate_version(
            pipeline_config.dataset.id,
            version_id,
            reason=reason,
            approve_review=approve_review,
        )
    except (OSError, ValueError, SQLAlchemyError) as exc:
        typer.secho(f"Revalidation failed: {_format_cli_error(exc)}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    finally:
        engine.dispose()

    typer.echo(result.model_dump_json())
    if result.quality_decision == QualityDecision.FAILED:
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
