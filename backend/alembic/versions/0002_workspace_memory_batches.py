"""Add persistent workspace history, research memory, and import batches.

Revision ID: 0002
Revises: 0001
Create Date: 2026-07-31
"""

from collections.abc import Sequence

from alembic import op

from app import models  # noqa: F401
from app.database import Base

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_TABLES = (
    "import_batches",
    "import_batch_items",
    "qa_turn_search_documents",
    "qa_turn_search_terms",
    "research_memory_topics",
    "research_memory_topic_support",
    "research_memory_traits",
    "research_memory_trait_support",
    "research_memory_snapshots",
)


def upgrade() -> None:
    Base.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    for name in reversed(_NEW_TABLES):
        table = Base.metadata.tables.get(name)
        if table is not None:
            table.drop(bind=bind, checkfirst=True)
