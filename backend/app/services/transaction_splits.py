"""Split transactions: one payment divided into allocations (category, amount, note).

The allocations of a transaction add up to its amount to the cent and take the transaction's sign
(an expense splits into negative parts, a refund into positive ones). While a transaction has
allocations, statistics, budgets and the category views count them instead of the transaction's own
category (`stats.line_*`); totals, the month tile and balances never change, because the sum does not.
Setting a category on the transaction itself ends the split.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Unprocessable
from app.core.money import ZERO
from app.models.categorization import Category
from app.models.enums import TransactionKind, TransactionStatus
from app.models.ledger import Transaction, TransactionSplit
from app.schemas.finance import SplitOut, SplitPartIn
from app.services.ownership import get_owned, get_owned_many


async def list_splits(db: AsyncSession, user_id: str, transaction_id: str) -> list[SplitOut]:
    rows = await db.execute(
        select(TransactionSplit, Category.name)
        .join(Category, TransactionSplit.category_id == Category.id)
        .where(TransactionSplit.transaction_id == transaction_id, TransactionSplit.user_id == user_id)
        .order_by(TransactionSplit.position, TransactionSplit.id)
    )
    return [
        SplitOut(id=s.id, category_id=s.category_id, category_name=name, amount=abs(s.amount), note=s.note)
        for s, name in rows.all()
    ]


async def split_counts(db: AsyncSession, user_id: str, transaction_ids: Sequence[str]) -> dict[str, int]:
    """Allocations per transaction, for the ids that have any."""
    if not transaction_ids:
        return {}
    rows = await db.execute(
        select(TransactionSplit.transaction_id, func.count())
        .where(TransactionSplit.user_id == user_id, TransactionSplit.transaction_id.in_(transaction_ids))
        .group_by(TransactionSplit.transaction_id)
    )
    return {txn_id: int(n) for txn_id, n in rows.all()}


def _check_parts(txn: Transaction, parts: Sequence[SplitPartIn]) -> None:
    if txn.kind != TransactionKind.REGULAR.value or txn.status == TransactionStatus.VOID.value:
        raise Unprocessable("Only a regular transaction can be split")
    total = sum((p.amount for p in parts), ZERO)
    if total != abs(txn.amount):
        raise Unprocessable(
            f"The parts add up to {total}, the transaction is {abs(txn.amount)}: they must be equal"
        )


async def set_splits(
    db: AsyncSession, user_id: str, transaction_id: str, parts: Sequence[SplitPartIn]
) -> list[SplitOut]:
    """Replace the transaction's allocations with `parts` (all or nothing). 404 for a foreign
    transaction or category, 422 when the parts do not add up."""
    txn = await get_owned(db, Transaction, user_id, transaction_id)
    await get_owned_many(db, Category, user_id, [p.category_id for p in parts])
    _check_parts(txn, parts)
    sign = Decimal(-1) if txn.amount < 0 else Decimal(1)
    await db.execute(delete(TransactionSplit).where(TransactionSplit.transaction_id == transaction_id))
    db.add_all(
        TransactionSplit(
            user_id=user_id,
            transaction_id=transaction_id,
            category_id=p.category_id,
            amount=sign * p.amount,
            note=p.note,
            position=i,
        )
        for i, p in enumerate(parts)
    )
    await db.commit()
    return await list_splits(db, user_id, transaction_id)


async def clear_splits(db: AsyncSession, user_id: str, transaction_id: str) -> None:
    """Remove the allocations; the transaction counts in its own category again."""
    await get_owned(db, Transaction, user_id, transaction_id)
    await db.execute(delete(TransactionSplit).where(TransactionSplit.transaction_id == transaction_id))
    await db.commit()
