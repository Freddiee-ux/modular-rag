"""Remove adapter selection from dataset records.

Revision ID: 0002_remove_dataset_adapter
Revises: 0001_initial_schema
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_remove_dataset_adapter"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Keep dataset metadata and run snapshots while removing the selector."""
    op.drop_column("datasets", "adapter")


def downgrade() -> None:
    """Restore the selector for older application revisions."""
    op.add_column("datasets", sa.Column("adapter", sa.String(length=64), nullable=True))
    op.execute(
        "UPDATE datasets SET adapter = CASE "
        "WHEN configuration #>> '{dataset,adapter}' ~ '^[a-z0-9][a-z0-9_-]{0,63}$' "
        "THEN configuration #>> '{dataset,adapter}' ELSE 'generic' END"
    )
    op.alter_column("datasets", "adapter", nullable=False)
