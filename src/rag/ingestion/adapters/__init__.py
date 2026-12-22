"""Dataset adapter contracts and explicit adapter selection mapping."""

from __future__ import annotations

from rag.core.config import DatasetPipelineConfig
from rag.ingestion.adapters.base import BaseAdapter
from rag.ingestion.adapters.generic import GenericAdapter
from rag.ingestion.adapters.joss import JOSSAdapter

ADAPTER_REGISTRY: dict[str, type[BaseAdapter]] = {
    "generic": GenericAdapter,
    "joss": JOSSAdapter,
}


def get_adapter(config: DatasetPipelineConfig) -> BaseAdapter:
    """Instantiate the dataset adapter specified by validated configuration.

    Args:
        config: Validated dataset pipeline configuration.

    Returns:
        A concrete ``BaseAdapter`` instance initialized with ``config``.

    Raises:
        ValueError: If ``config.dataset.adapter`` is not registered.
    """
    adapter_name = config.dataset.adapter
    adapter_cls = ADAPTER_REGISTRY.get(adapter_name)
    if adapter_cls is None:
        supported = ", ".join(sorted(ADAPTER_REGISTRY))
        raise ValueError(
            f"Unsupported dataset adapter '{adapter_name}'. Supported adapters: {supported}."
        )
    return adapter_cls(config=config)


__all__ = [
    "ADAPTER_REGISTRY",
    "BaseAdapter",
    "GenericAdapter",
    "JOSSAdapter",
    "get_adapter",
]
