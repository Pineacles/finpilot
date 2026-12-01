"""The broker's instrument type (etf, stock, ...) on symbol classifications.

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("symbol_classifications", sa.Column("instrument_type", sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column("symbol_classifications", "instrument_type")
