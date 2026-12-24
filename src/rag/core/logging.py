"""Standard library logging configuration for the RAG application."""

from __future__ import annotations

import logging
import sys

LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_HANDLER_MARKER = "_modular_rag_console_handler"
_THIRD_PARTY_LOGGERS = (
    "docling",
    "docling_core",
    "docling_parse",
    "rapidocr",
    "huggingface_hub",
    "PIL",
    "requests",
    "urllib3",
)
# These log raw HTTP response bodies on errors, which can echo prompts or document content.
_DISABLED_LOGGERS = ("docling.utils.api_image_request", "docling.utils.utils")


def clamp_third_party_loggers() -> None:
    """Keep document contents out of third-party debug and info logs."""
    for name in _THIRD_PARTY_LOGGERS:
        logger = logging.getLogger(name)
        if logger.level < logging.WARNING:
            logger.setLevel(logging.WARNING)
    for name in _DISABLED_LOGGERS:
        logging.getLogger(name).disabled = True


def configure_logging(level: str | int = "INFO") -> logging.Logger:
    """Configure application console logging without duplicating handlers.

    Args:
        level: Logging severity name (e.g. ``"INFO"``) or numeric level.

    Returns:
        The configured root logger.
    """
    resolved_level = _parse_log_level(level)
    root_logger = logging.getLogger()
    root_logger.setLevel(resolved_level)
    clamp_third_party_loggers()

    formatter = logging.Formatter(fmt=LOG_FORMAT, datefmt=DATE_FORMAT)

    existing_handler = next(
        (handler for handler in root_logger.handlers if getattr(handler, _HANDLER_MARKER, False)),
        None,
    )
    if existing_handler is not None:
        existing_handler.setLevel(resolved_level)
        existing_handler.setFormatter(formatter)
        return root_logger

    console_handler = logging.StreamHandler(stream=sys.stderr)
    console_handler.setLevel(resolved_level)
    console_handler.setFormatter(formatter)
    setattr(console_handler, _HANDLER_MARKER, True)
    root_logger.addHandler(console_handler)
    return root_logger


def _parse_log_level(level: str | int) -> int:
    """Convert a string or integer log level into a valid logging level integer."""
    if isinstance(level, int):
        return level

    normalized = level.strip().upper()
    numeric_level = logging.getLevelNamesMapping().get(normalized)
    if numeric_level is None:
        valid_levels = ", ".join(sorted(logging.getLevelNamesMapping().keys()))
        raise ValueError(f"Invalid log level '{level}'. Expected one of: {valid_levels}.")
    return numeric_level
