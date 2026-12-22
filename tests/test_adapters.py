"""Unit tests for dataset adapter contracts and adapter selection."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from rag.core.config import load_dataset_config
from rag.ingestion.adapters import (
    BaseAdapter,
    GenericAdapter,
    JOSSAdapter,
    get_adapter,
)


def test_base_adapter_cannot_be_instantiated_directly(project_root: Path) -> None:
    config = load_dataset_config(project_root / "configs" / "datasets" / "generic.yaml")

    with pytest.raises(TypeError):
        BaseAdapter(config)  # type: ignore[abstract]


def test_concrete_adapter_skeletons_implement_contract_and_raise_not_implemented(
    project_root: Path,
) -> None:
    generic_cfg = load_dataset_config(project_root / "configs" / "datasets" / "generic.yaml")
    joss_cfg = load_dataset_config(project_root / "configs" / "datasets" / "joss.yaml")

    generic_adapter = GenericAdapter(generic_cfg)
    joss_adapter = JOSSAdapter(joss_cfg)

    assert isinstance(generic_adapter, BaseAdapter)
    assert isinstance(joss_adapter, BaseAdapter)
    assert generic_adapter.config == generic_cfg
    assert joss_adapter.config == joss_cfg

    with pytest.raises(NotImplementedError):
        list(generic_adapter.discover())

    with pytest.raises(NotImplementedError):
        list(joss_adapter.discover())


def test_adapter_factory_selects_expected_adapter(project_root: Path) -> None:
    generic_cfg = load_dataset_config(project_root / "configs" / "datasets" / "generic.yaml")
    joss_cfg = load_dataset_config(project_root / "configs" / "datasets" / "joss.yaml")

    assert isinstance(get_adapter(generic_cfg), GenericAdapter)
    assert isinstance(get_adapter(joss_cfg), JOSSAdapter)


def test_unsupported_adapter_raises_clear_error(write_yaml: Callable[[str, Any], Path]) -> None:
    config_path = write_yaml(
        "unsupported_adapter.yaml",
        {
            "dataset": {
                "id": "custom_ds",
                "name": "Custom Dataset",
                "adapter": "unknown_adapter",
            },
            "source": {
                "type": "local",
                "path": "data/sources/custom_ds",
                "recursive": True,
            },
            "ingestion": {
                "allowed_extensions": [".pdf"],
                "hash_algorithm": "sha256",
            },
            "storage": {
                "raw_path": "data/raw/custom_ds",
            },
        },
    )
    config = load_dataset_config(config_path)

    with pytest.raises(ValueError, match="Unsupported dataset adapter 'unknown_adapter'"):
        get_adapter(config)
