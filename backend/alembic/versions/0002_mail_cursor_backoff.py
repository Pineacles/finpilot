"""Mail reader backoff state on `mail_cursors` (P2-08).

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "mail_cursors",
        sa.Column("failure_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column("mail_cursors", sa.Column("failing_since", sa.DateTime(timezone=True), nullable=True))
    op.add_column("mail_cursors", sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("mail_cursors", "next_attempt_at")
    op.drop_column("mail_cursors", "failing_since")
    op.drop_column("mail_cursors", "failure_count")
