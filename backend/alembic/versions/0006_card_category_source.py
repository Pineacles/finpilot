"""Allow `category_source = 'card'`: the card issuer's own category printed on a statement line.

No row is changed. The downgrade turns `card` lines into `merchant` lines (the nearest older
source: an automatic category the next run may replace) before it narrows the check again.

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "category_source IS NULL OR category_source IN ('rule', 'merchant', 'history', 'classifier', 'ai', 'agent', 'user', 'trip')"
NEW = "category_source IS NULL OR category_source IN ('rule', 'merchant', 'history', 'classifier', 'ai', 'agent', 'user', 'trip', 'card')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_transactions_category_source"), "transactions", type_="check")
    op.create_check_constraint(op.f("ck_transactions_category_source"), "transactions", NEW)


def downgrade() -> None:
    op.execute("UPDATE transactions SET category_source = 'merchant' WHERE category_source = 'card'")
    op.execute(
        "UPDATE transactions SET trip_prev_category_source = 'merchant' WHERE trip_prev_category_source = 'card'"
    )
    op.drop_constraint(op.f("ck_transactions_category_source"), "transactions", type_="check")
    op.create_check_constraint(op.f("ck_transactions_category_source"), "transactions", OLD)
