"""JOSS metadata comes from paths alone."""

from pathlib import Path

from rag.core.config import load_dataset_config
from rag.ingestion.adapters import get_adapter


def test_joss_export_inventory(project_root: Path, tmp_path: Path) -> None:
    config = load_dataset_config(project_root / "configs/datasets/joss.yaml")
    config.source.path = tmp_path
    expected = {
        "alpha/tickets/007.md": {
            "product": "alpha",
            "document_type": "ticket",
            "ticket_code": "007",
        },
        "beta/tickets/007.md": {"product": "beta", "document_type": "ticket", "ticket_code": "007"},
        "alpha/index.md": {"product": "alpha", "document_type": "index"},
        "alpha/guide.DOCX": {"product": "alpha", "document_type": "manual"},
        "alpha/tickets/notes.md": {},
        "alpha/hidden.ini": {},
    }
    for source_id in expected:
        path = tmp_path / source_id
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"synthetic")

    documents = list(get_adapter(config).discover())
    assert [doc.source_id for doc in documents] == sorted(expected)
    for doc in documents:
        assert doc.dataset_id == "joss"
        assert doc.metadata == expected[doc.source_id]
