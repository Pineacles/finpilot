"""Index for the category screens: one category's rows, newest first.

The category page lists a category's transactions (`WHERE user_id = ? AND category_id = ?
ORDER BY date DESC, id DESC LIMIT 50`) and sums them per month over the last year (`... AND date >= ?`).
`ix_txn_category_id` finds the category's rows but not in date order, so every request sorts them; the
user and date index reads the whole ledger newest first and filters. This index serves both shapes
straight from the index. `ix_txn_category_id` stays: the composite foreign key (category_id, user_id)
needs it for ON DELETE SET NULL.

Revision ID: 0007
Revises: 0006
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_txn_user_category_date",
        "transactions",
        ["user_id", "category_id", sa.literal_column("date DESC"), sa.literal_column("id DESC")],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_txn_user_category_date", table_name="transactions")
