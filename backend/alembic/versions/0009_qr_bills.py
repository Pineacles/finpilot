"""Swiss QR-bills the owner scanned or pasted.

Revision ID: 0009
Revises: 0008
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "qr_bills",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("creditor_name", sa.String(length=70), nullable=False),
        sa.Column("creditor_address", sa.String(length=200), nullable=True),
        sa.Column("iban", sa.String(length=21), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=True),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("reference_type", sa.String(length=4), nullable=False),
        sa.Column("reference", sa.String(length=27), nullable=True),
        sa.Column("message", sa.String(length=140), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=8), server_default="open", nullable=False),
        sa.Column("paid_on", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('open', 'paid')", name=op.f("ck_qr_bills_status")),
        sa.CheckConstraint(
            "reference_type IN ('QRR', 'SCOR', 'NON')", name=op.f("ck_qr_bills_reference_type")
        ),
        sa.CheckConstraint("amount IS NULL OR amount >= 0", name=op.f("ck_qr_bills_amount")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_qr_bills_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_qr_bills")),
        sa.UniqueConstraint("user_id", "payload_hash", name="uq_qr_bills_user_payload"),
    )
    op.create_index("ix_qr_bills_user_status_due", "qr_bills", ["user_id", "status", "due_date"])


def downgrade() -> None:
    op.drop_index("ix_qr_bills_user_status_due", table_name="qr_bills")
    op.drop_table("qr_bills")
