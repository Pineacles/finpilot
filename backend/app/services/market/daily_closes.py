"""The `daily_closes` table: one close per symbol and day, so price series need no live call.

Two writers fill it. The quotes job stores each fresh quote as the day's close (`source = quote`):
the job runs all day, so the last write of a day is that day's close. A symbol seen for the first
time is backfilled from the price feed once (`source = feed`, daily closes of the last five
years); a `quote` row is never replaced by a backfill. Readers take the rows first and only fall
back to a live call when a symbol has none.
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import quantize_to, to_decimal
from app.models.portfolio import DailyClose
from app.services.market.currency import normalize_currency
from app.services.market.prices import get_history

BACKFILL_RANGE = "5y"
# A backfill that found nothing (unlisted symbol, feed down) is not retried for this long.
RETRY_AFTER_S = 3600.0
_failed: dict[str, float] = {}


def _row(symbol: str, day: dt.date, close: Decimal, currency: str, source: str) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "close_date": day,
        "close": quantize_to(to_decimal(close), "0.000001"),
        "currency": normalize_currency(currency)[0][:3],
        "source": source,
    }


async def record_quote_closes(db: AsyncSession, quotes: dict[str, dict[str, Any]]) -> int:
    """Store the fresh quotes as the close of their day (UTC date of the quote). Stale fallbacks
    (`quote_fetch_failed`) and non-positive prices are skipped. Returns the rows written."""
    rows = []
    for symbol, q in quotes.items():
        price = q.get("price")
        if q.get("quote_fetch_failed") or price is None or to_decimal(price) <= 0:
            continue
        as_of = q.get("as_of")
        day = (
            as_of.astimezone(dt.UTC).date()
            if isinstance(as_of, dt.datetime)
            else dt.datetime.now(dt.UTC).date()
        )
        rows.append(_row(symbol, day, price, q.get("currency") or "USD", "quote"))
    if rows:
        stmt = pg_insert(DailyClose).values(rows)
        await db.execute(
            stmt.on_conflict_do_update(
                index_elements=[DailyClose.symbol, DailyClose.close_date],
                set_={"close": stmt.excluded.close, "currency": stmt.excluded.currency, "source": "quote"},
            )
        )
    return len(rows)


async def store_closes(
    db: AsyncSession, symbol: str, currency: str, closes: Iterable[tuple[dt.date, Decimal]], source: str
) -> int:
    """Insert closes that are not stored yet (an existing row, whatever its source, is kept)."""
    rows = [_row(symbol, day, close, currency, source) for day, close in closes if to_decimal(close) > 0]
    if not rows:
        return 0
    for start in range(0, len(rows), 1000):
        stmt = pg_insert(DailyClose).values(rows[start : start + 1000]).on_conflict_do_nothing()
        await db.execute(stmt)
    return len(rows)


async def stored_count(db: AsyncSession, symbol: str) -> int:
    return int(
        (
            await db.execute(select(func.count()).select_from(DailyClose).where(DailyClose.symbol == symbol))
        ).scalar_one()
    )


async def backfill(db: AsyncSession, symbol: str, currency: str) -> int:
    """Fetch the symbol's daily closes from the price feed and store the missing days."""
    history = await get_history(symbol, range=BACKFILL_RANGE, interval="1d")
    closes = [(dt.date.fromisoformat(h["date"][:10]), to_decimal(h["close"])) for h in history]
    return await store_closes(db, symbol, currency, closes, "feed")


async def ensure_backfilled(db: AsyncSession, symbol: str, currency: str) -> None:
    """Backfill on first use: a symbol with no stored closes at all is fetched once (then at most
    once an hour while the feed has nothing). Does not commit."""
    if await stored_count(db, symbol) > 0:
        return
    last_try = _failed.get(symbol)
    if last_try is not None and time.monotonic() - last_try < RETRY_AFTER_S:
        return
    if await backfill(db, symbol, currency) == 0:
        _failed[symbol] = time.monotonic()


async def closes_since(db: AsyncSession, symbol: str, since: dt.date | None) -> list[tuple[dt.date, Decimal]]:
    """Stored closes of one symbol from `since` (all when None), oldest first."""
    stmt = select(DailyClose.close_date, DailyClose.close).where(DailyClose.symbol == symbol)
    if since is not None:
        stmt = stmt.where(DailyClose.close_date >= since)
    return [(d, c) for d, c in (await db.execute(stmt.order_by(DailyClose.close_date))).all()]
