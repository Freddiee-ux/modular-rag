"""Retain past parse attempts with one current result per parser profile."""

import sqlalchemy as sa
from alembic import op

revision = "0005_parse_attempts"
down_revision = "0004_chunking_schema"
branch_labels = None
depends_on = None

_TABLE = "parsed_documents"
_PROFILE = ["version_id", "parser_name", "parser_version", "parser_config_hash"]
_ORIGINAL_UNIQUE = "uq_parsed_documents_version_parser_config"
_CURRENT_UNIQUE = "uq_parsed_documents_current_profile"


def upgrade() -> None:
    op.add_column(
        _TABLE, sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.true())
    )
    op.create_index(
        _CURRENT_UNIQUE,
        _TABLE,
        _PROFILE,
        unique=True,
        postgresql_where=sa.text("is_current = true"),
    )
    op.drop_constraint(_ORIGINAL_UNIQUE, _TABLE, type_="unique")


def downgrade() -> None:
    # The old schema cannot store repeated profiles. Fail rather than delete past attempts.
    op.create_unique_constraint(_ORIGINAL_UNIQUE, _TABLE, _PROFILE)
    op.drop_index(_CURRENT_UNIQUE, table_name=_TABLE)
    op.drop_column(_TABLE, "is_current")
