"""Saved loan scenarios ("Can I afford it?").

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    zero = sa.text("0")
    op.create_table(
        "loan_scenarios",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("price", sa.Numeric(14, 2), nullable=False),
        sa.Column("down_payment", sa.Numeric(14, 2), server_default=zero, nullable=False),
        sa.Column("interest_pct", sa.Numeric(6, 3), nullable=False),
        sa.Column("term_months", sa.Integer(), nullable=False),
        sa.Column("insurance_monthly", sa.Numeric(14, 2), server_default=zero, nullable=False),
        sa.Column("fuel_monthly", sa.Numeric(14, 2), server_default=zero, nullable=False),
        sa.Column("tax_yearly", sa.Numeric(14, 2), server_default=zero, nullable=False),
        sa.Column("maintenance_monthly", sa.Numeric(14, 2), server_default=zero, nullable=False),
        sa.Column("current_car_monthly", sa.Numeric(14, 2), nullable=True),
        sa.Column("net_salary_monthly", sa.Numeric(14, 2), nullable=True),
        sa.Column("spending_monthly", sa.Numeric(14, 2), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "down_payment >= 0 AND down_payment <= price", name=op.f("ck_loan_scenarios_down_payment")
        ),
        sa.CheckConstraint("term_months >= 1", name=op.f("ck_loan_scenarios_term")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_loan_scenarios_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_loan_scenarios")),
    )
    op.create_index("ix_loan_scenarios_user_id", "loan_scenarios", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_loan_scenarios_user_id", table_name="loan_scenarios")
    op.drop_table("loan_scenarios")
