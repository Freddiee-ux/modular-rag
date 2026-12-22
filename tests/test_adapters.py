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


def test_concrete_adapters_implement_base_contract(project_root: Path) -> None:
    generic_cfg = load_dataset_config(project_root / "configs" / "datasets" / "generic.yaml")
    joss_cfg = load_dataset_config(project_root / "configs" / "datasets" / "joss.yaml")

    generic_adapter = GenericAdapter(generic_cfg)
    joss_adapter = JOSSAdapter(joss_cfg)

    assert isinstance(generic_adapter, BaseAdapter)
    assert isinstance(joss_adapter, BaseAdapter)
    assert generic_adapter.config == generic_cfg
    assert joss_adapter.config == joss_cfg


def test_generic_adapter_inventories_files_with_dataset_scoped_ids(
    project_root: Path, tmp_path: Path
) -> None:
    config_path = project_root / "configs" / "datasets" / "generic.yaml"
    first = load_dataset_config(config_path, project_root=tmp_path / "first")
    second = load_dataset_config(config_path, project_root=tmp_path / "second")
    second.dataset.id = "second"
    for config in (first, second):
        folder = config.source.path / "nested"
        folder.mkdir(parents=True)
        (folder / "guide.TXT").write_bytes(b"abc")
        (config.source.path / "unknown.bin").touch()
        (config.source.path / "README").write_bytes(b"example")
        (config.source.path / " leading.txt").write_bytes(b"example")

    docs = list(GenericAdapter(first).discover())
    assert [(doc.source_id, doc.file_extension, doc.file_size) for doc in docs] == [
        (" leading.txt", ".txt", 7),
        ("README", ".no-extension", 7),
        ("nested/guide.TXT", ".txt", 3),
        ("unknown.bin", ".bin", 0),
    ]
    assert all(doc.dataset_id == first.dataset.id and doc.metadata == {} for doc in docs)
    assert docs[0].file_name == " leading.txt"
    assert docs[2].file_path == first.source.path / "nested" / "guide.TXT"
    assert list(GenericAdapter(first).discover()) == docs
    second_docs = list(GenericAdapter(second).discover())
    assert [doc.source_id for doc in second_docs] == [doc.source_id for doc in docs]
    assert all(doc.dataset_id == "second" for doc in second_docs)

    second.source.recursive = False
    assert [doc.source_id for doc in GenericAdapter(second).discover()] == [
        " leading.txt",
        "README",
        "unknown.bin",
    ]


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
