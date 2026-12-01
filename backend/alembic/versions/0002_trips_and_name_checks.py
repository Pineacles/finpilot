"""Trips, the names the owner checked, and the "trip" category source.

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

OLD = "category_source IS NULL OR category_source IN ('rule', 'merchant', 'history', 'classifier', 'ai', 'agent', 'user')"
NEW = "category_source IS NULL OR category_source IN ('rule', 'merchant', 'history', 'classifier', 'ai', 'agent', 'user', 'trip')"


def upgrade() -> None:
    op.create_table(
        "trips",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("count_in_averages", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("end_date >= start_date", name=op.f("ck_trips_dates")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_trips_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trips")),
        sa.UniqueConstraint("id", "user_id", name="uq_trips_id_user_id"),
    )
    op.create_index("ix_trips_user_start", "trips", ["user_id", "start_date"])
    op.create_table(
        "name_checks",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_name_checks_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", "key", name=op.f("pk_name_checks")),
    )
    op.add_column("transactions", sa.Column("trip_id", sa.Uuid(), nullable=True))
    op.add_column("transactions", sa.Column("trip_prev_category_id", sa.Uuid(), nullable=True))
    op.add_column("transactions", sa.Column("trip_prev_category_source", sa.String(length=12), nullable=True))
    op.create_foreign_key(
        op.f("fk_transactions_trip_id_user_id_trips"),
        "transactions",
        "trips",
        ["trip_id", "user_id"],
        ["id", "user_id"],
        ondelete="SET NULL (trip_id)",
    )
    op.create_index("ix_txn_trip_id", "transactions", ["trip_id"])
    op.drop_constraint(op.f("ck_transactions_category_source"), "transactions", type_="check")
    op.create_check_constraint(op.f("ck_transactions_category_source"), "transactions", NEW)


def downgrade() -> None:
    op.execute("UPDATE transactions SET category_source = 'user' WHERE category_source = 'trip'")
    op.drop_constraint(op.f("ck_transactions_category_source"), "transactions", type_="check")
    op.create_check_constraint(op.f("ck_transactions_category_source"), "transactions", OLD)
    op.drop_index("ix_txn_trip_id", table_name="transactions")
    op.drop_constraint(op.f("fk_transactions_trip_id_user_id_trips"), "transactions", type_="foreignkey")
    op.drop_column("transactions", "trip_prev_category_source")
    op.drop_column("transactions", "trip_prev_category_id")
    op.drop_column("transactions", "trip_id")
    op.drop_table("name_checks")
    op.drop_index("ix_trips_user_start", table_name="trips")
    op.drop_table("trips")
