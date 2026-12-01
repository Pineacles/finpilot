"""Data hues of the design: each category and each holding wears one of six colours (index 0 to 5).

A new entity gets the least used index (the lowest one on a tie), so the first six holdings get
six different hues in the order they were first bought. For holdings only the hues of the symbols
still held count as used: the hue of a fully sold symbol stays its own (it comes back unchanged if
it is bought again) but is free for a new holding to take, before any hue in use is shared. The index belongs to the entity and never
changes when a filter or a ranking changes the set shown.

Categories keep theirs in `categories.color_index`. Holdings keep theirs in `holding_colors`, per
user and symbol, because a fully sold position row is deleted and its colour must outlive it.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence

from dateutil.relativedelta import relativedelta
from sqlalchemy import and_, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Invalid
from app.models.categorization import Category
from app.models.ledger import Transaction, TransactionSplit
from app.models.portfolio import HoldingColor, StockPosition, StockTransaction
from app.services.stats import SPLIT_JOIN, counts_in_flow, is_spending_row, line_category_id, line_spend

COLOR_SLOTS = 6


def check_index(value: int | None) -> int | None:
    if value is not None and not 0 <= value < COLOR_SLOTS:
        raise Invalid(f"color_index must be between 0 and {COLOR_SLOTS - 1}")
    return value


def least_used(used: Iterable[int | None]) -> int:
    """The index in use the fewest times; the lowest index wins a tie."""
    counts = [0] * COLOR_SLOTS
    for index in used:
        if index is not None and 0 <= index < COLOR_SLOTS:
            counts[index] += 1
    return counts.index(min(counts))


async def next_category_color(db: AsyncSession, user_id: str) -> int:
    rows = await db.execute(select(Category.color_index).where(Category.user_id == user_id))
    return least_used(rows.scalars().all())


async def _holding_colors(db: AsyncSession, user_id: str) -> dict[str, int]:
    rows = await db.execute(
        select(HoldingColor.symbol, HoldingColor.color_index).where(HoldingColor.user_id == user_id)
    )
    return {symbol: index for symbol, index in rows.all()}


async def _held_symbols(db: AsyncSession, user_id: str) -> set[str]:
    rows = await db.execute(select(StockPosition.symbol).where(StockPosition.user_id == user_id))
    return set(rows.scalars().all())


async def ensure_holding_colors(db: AsyncSession, user_id: str, symbols: Iterable[str]) -> dict[str, int]:
    """The colour of each symbol, assigning the missing ones in the order they were first bought.

    A new colour is inserted with ON CONFLICT DO NOTHING and the rows are read again, so two
    requests that assign at the same time end up with one colour per symbol (the first insert wins).
    Hues of symbols no longer held count as free. Flushes new rows (the caller commits). CASH has
    no colour and is skipped.
    """
    wanted = {s for s in symbols if s != "CASH"}
    have = await _holding_colors(db, user_id)
    missing = wanted - have.keys()
    if missing:
        held = await _held_symbols(db, user_id) | wanted
        found = await db.execute(
            select(StockTransaction.symbol, func.min(StockTransaction.executed_at))
            .where(StockTransaction.user_id == user_id, StockTransaction.symbol.in_(missing))
            .group_by(StockTransaction.symbol)
        )
        first_seen: dict[str, dt.datetime] = {symbol: first for symbol, first in found.all()}
        in_use = {s: i for s, i in have.items() if s in held}
        # A symbol without a trade (an imported position) sorts after those with one, by name.
        for symbol in sorted(missing, key=lambda s: (s not in first_seen, first_seen.get(s), s)):
            index = least_used(in_use.values())
            await db.execute(
                pg_insert(HoldingColor)
                .values(user_id=user_id, symbol=symbol, color_index=index)
                .on_conflict_do_nothing(index_elements=[HoldingColor.user_id, HoldingColor.symbol])
            )
            in_use[symbol] = index
        have = await _holding_colors(db, user_id)  # whoever won the race decided
    return {s: have[s] for s in wanted}


async def set_holding_color(db: AsyncSession, user_id: str, symbol: str, color_index: int) -> None:
    check_index(color_index)
    row = await db.get(HoldingColor, (user_id, symbol))
    if row is None:
        db.add(HoldingColor(user_id=user_id, symbol=symbol, color_index=color_index))
    else:
        row.color_index = color_index
    await db.flush()


def assign_distinct(
    ranked: Sequence[tuple[str, int | None]], top: int = COLOR_SLOTS
) -> list[tuple[str, int | None, int]]:
    """Give the first `top` of `ranked` (category id, current index; best first) the slots in palette
    order: rank 1 gets index 0, rank 2 index 1, and so on.

    Only neighbouring slots (0-1, 1-2, ... 4-5) are checked to be easy to tell apart, and views sort
    categories by amount, so categories next to each other in a sorted list get neighbouring hues.
    The top are pairwise distinct as a result. At most `COLOR_SLOTS` categories are considered, since
    more cannot all differ. Returns (id, old, new) for each category whose index changes, in rank
    order. Categories after the top are not looked at."""
    chosen = ranked[: min(top, COLOR_SLOTS)]
    return [(cid, old, rank) for rank, (cid, old) in enumerate(chosen) if old != rank]


async def plan_category_colors(
    db: AsyncSession, user_id: str, today: dt.date, top: int = COLOR_SLOTS, months: int = 12
) -> list[tuple[str, int | None, int]]:
    """The colour changes `rebalance_category_colors` would make. Writes nothing.

    Categories are ranked by what they cost over the last `months` months (the running one
    included), by the rules of the spending statistics: the category a row or split part carries,
    transfers, trips and bill settlements left out, refunds counted negatively. Ties go to the
    category id."""
    start = today.replace(day=1) - relativedelta(months=months - 1)
    end = today.replace(day=1) + relativedelta(months=1, days=-1)
    total = func.coalesce(func.sum(line_spend()), 0)
    rows = await db.execute(
        select(Category.id, Category.color_index, total.label("total"))
        .select_from(Transaction)
        .outerjoin(TransactionSplit, SPLIT_JOIN)
        .join(Category, and_(Category.id == line_category_id(), Category.user_id == user_id))
        .where(
            Transaction.user_id == user_id,
            counts_in_flow(lines=True),
            is_spending_row(),
            Transaction.date >= start,
            Transaction.date <= end,
        )
        .group_by(Category.id, Category.color_index)
        .having(total > 0)
        .order_by(total.desc(), Category.id)
    )
    return assign_distinct([(cid, index) for cid, index, _total in rows.all()], top)


async def rebalance_category_colors(
    db: AsyncSession, user_id: str, today: dt.date, top: int = COLOR_SLOTS, months: int = 12
) -> list[tuple[str, int | None, int]]:
    """Recolour the user's top spending categories in palette order by rank (see `assign_distinct`); returns the changes
    (category id, old index, new index). Flushes (the caller commits)."""
    changes = await plan_category_colors(db, user_id, today, top, months)
    for category_id, _old, new in changes:
        await db.execute(
            update(Category)
            .where(Category.id == category_id, Category.user_id == user_id)
            .values(color_index=new)
        )
    await db.flush()
    return changes
