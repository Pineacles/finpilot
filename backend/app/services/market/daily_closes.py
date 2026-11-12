"""The `daily_closes` table: one close per symbol and day, so price series need no live call.

Two writers fill it. The quotes job stores each fresh quote as the close of the market day it was
traded on (`source = quote`, dated by the quote's market time, so weekends and holidays get no row):
the job runs all day, so the last write of a day is that day's close. A symbol is backfilled from the
price feed (`source = feed`, daily closes of the last five years) on first use and whenever its
earliest stored close lies after the start of a range a reader asks for; the feed overwrites `quote`
rows of past days (a quote taken mid-day is not a close) but keeps today's. A symbol is asked at most
once a day after a success and at most once an hour after a failure. Readers take the rows first and
fall back to the feed when the stored series is sparse.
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
# After a successful backfill the symbol is not asked again for this long (a recent listing has
# nothing earlier to give, however often a long range is requested).
REFRESH_AFTER_S = 86400.0
# symbol -> (monotonic time of the last backfill, whether it found closes): `backfilled_at` per symbol
_backfilled: dict[str, tuple[float, bool]] = {}


def _row(symbol: str, day: dt.date, close: Decimal, currency: str, source: str) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "close_date": day,
        "close": quantize_to(to_decimal(close), "0.000001"),
        "currency": normalize_currency(currency)[0][:3],
        "source": source,
    }


def market_day(quote: dict[str, Any]) -> dt.date | None:
    """The trading day of a quote: the date of its market time (the last trade, in the exchange's
    own time zone), not of the moment it was fetched: a quote fetched on a Saturday belongs to the
    Friday it was traded (a crypto market that trades on Saturday gets Saturday). A quote without a
    market time (a stored one) falls back to the fetch time, and a Saturday or Sunday then gives no
    day at all."""
    traded = quote.get("market_time")
    if isinstance(traded, dt.datetime):
        offset = dt.timedelta(seconds=int(quote.get("exchange_gmtoffset") or 0))
        return (traded.astimezone(dt.UTC) + offset).date()
    as_of = quote.get("as_of")
    fetched = as_of.astimezone(dt.UTC) if isinstance(as_of, dt.datetime) else dt.datetime.now(dt.UTC)
    return None if fetched.weekday() >= 5 else fetched.date()


async def record_quote_closes(db: AsyncSession, quotes: dict[str, dict[str, Any]]) -> int:
    """Store the fresh quotes as the close of their trading day (`market_day`). Stale fallbacks
    (`quote_fetch_failed`), non-positive prices and quotes of a weekend are skipped. Returns the
    rows written."""
    rows = []
    for symbol, q in quotes.items():
        price = q.get("price")
        if q.get("quote_fetch_failed") or price is None or to_decimal(price) <= 0:
            continue
        day = market_day(q)
        if day is None:
            continue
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
    db: AsyncSession,
    symbol: str,
    currency: str,
    closes: Iterable[tuple[dt.date, Decimal]],
    source: str,
    *,
    replace_quotes_before: dt.date | None = None,
) -> int:
    """Insert closes that are not stored yet (an existing row, whatever its source, is kept). With
    `replace_quotes_before`, a `quote` row of an earlier day is replaced: a quote taken during the
    day is not that day's close, the feed's value is."""
    rows = [_row(symbol, day, close, currency, source) for day, close in closes if to_decimal(close) > 0]
    if not rows:
        return 0
    for start in range(0, len(rows), 1000):
        stmt = pg_insert(DailyClose).values(rows[start : start + 1000])
        if replace_quotes_before is None:
            await db.execute(stmt.on_conflict_do_nothing())
            continue
        await db.execute(
            stmt.on_conflict_do_update(
                index_elements=[DailyClose.symbol, DailyClose.close_date],
                set_={"close": stmt.excluded.close, "currency": stmt.excluded.currency, "source": source},
                where=(DailyClose.source == "quote") & (DailyClose.close_date < replace_quotes_before),
            )
        )
    return len(rows)


async def stored_count(db: AsyncSession, symbol: str) -> int:
    return int(
        (
            await db.execute(select(func.count()).select_from(DailyClose).where(DailyClose.symbol == symbol))
        ).scalar_one()
    )


async def backfill(db: AsyncSession, symbol: str, currency: str) -> int:
    """Fetch the symbol's daily closes from the price feed and store the missing days (past days
    recorded from a quote are replaced by the feed's close)."""
    history = await get_history(symbol, range=BACKFILL_RANGE, interval="1d")
    closes = [(dt.date.fromisoformat(h["date"][:10]), to_decimal(h["close"])) for h in history]
    today = dt.datetime.now(dt.UTC).date()
    return await store_closes(db, symbol, currency, closes, "feed", replace_quotes_before=today)


async def earliest_close(db: AsyncSession, symbol: str) -> dt.date | None:
    return (
        await db.execute(select(func.min(DailyClose.close_date)).where(DailyClose.symbol == symbol))
    ).scalar_one()


async def ensure_backfilled(
    db: AsyncSession, symbol: str, currency: str, since: dt.date | None = None
) -> None:
    """Backfill when the stored closes do not reach back to `since` (the start of the range asked
    for; None = all history, which is asked once a day). A symbol is not asked again for a day after
    a success, nor for an hour after a failure, so a recent listing or a feed outage costs no repeated
    calls. Does not commit."""
    earliest = await earliest_close(db, symbol)
    if earliest is not None and since is not None and earliest <= since:
        return
    last = _backfilled.get(symbol)
    if last is not None:
        waited = time.monotonic() - last[0]
        if waited < (REFRESH_AFTER_S if last[1] else RETRY_AFTER_S):
            return
    found = await backfill(db, symbol, currency) > 0
    _backfilled[symbol] = (time.monotonic(), found)


async def closes_since(db: AsyncSession, symbol: str, since: dt.date | None) -> list[tuple[dt.date, Decimal]]:
    """Stored closes of one symbol from `since` (all when None), oldest first."""
    stmt = select(DailyClose.close_date, DailyClose.close).where(DailyClose.symbol == symbol)
    if since is not None:
        stmt = stmt.where(DailyClose.close_date >= since)
    return [(d, c) for d, c in (await db.execute(stmt.order_by(DailyClose.close_date))).all()]
