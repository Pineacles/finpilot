"""Months that hold card spending no bill itemises yet (the "Card spending not itemised" rows).

Those rows are placeholders (`ingest/card_gaps.py`): no spending, no income, they only keep the
balance honest until the card bill is imported. Once it is, the rows are recomputed away and the
note this feeds disappears.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, to_decimal
from app.ingest.card_gaps import MERCHANT, SOURCE
from app.models.ledger import Transaction


async def not_itemised_by_month(db: AsyncSession, user_id: str) -> list[tuple[str, Decimal]]:
    """`(YYYY-MM, amount)`, oldest first, for every month with a positive amount of placeholder debits."""
    month = func.to_char(Transaction.date, "YYYY-MM")
    rows = await db.execute(
        select(month, func.sum(-Transaction.amount))
        .where(
            Transaction.user_id == user_id,
            Transaction.source == SOURCE,
            Transaction.kind == "adjustment",
            Transaction.merchant == MERCHANT,
            Transaction.status != "void",
        )
        .group_by(month)
        .order_by(month)
    )
    out = [(m, to_decimal(total)) for m, total in rows.all()]
    return [(m, a) for m, a in out if a > ZERO]
