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
from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Invalid
from app.models.categorization import Category
from app.models.portfolio import HoldingColor, StockPosition, StockTransaction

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
