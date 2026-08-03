"""Add immutable material scope snapshots to QA turns.

Revision ID: 0003
Revises: 0002
Create Date: 2026-08-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    existing_columns = {
        column["name"] for column in sa.inspect(op.get_bind()).get_columns("qa_turns")
    }
    if "material_scope" in existing_columns:
        return
    op.add_column(
        "qa_turns",
        sa.Column(
            "material_scope",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )


def downgrade() -> None:
    existing_columns = {
        column["name"] for column in sa.inspect(op.get_bind()).get_columns("qa_turns")
    }
    if "material_scope" in existing_columns:
        op.drop_column("qa_turns", "material_scope")
