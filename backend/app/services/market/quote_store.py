"""The `quotes` table: last known quote per symbol (market data, not user-owned).

It backs the in-memory quote cache so a restart does not lose the last known
prices, and it is what valuation falls back to when a live fetch fails.
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.money import ZERO, quantize_to, to_decimal
from app.models.portfolio import Quote
from app.services.market.currency import normalize_currency, normalize_price

_CHANGE_PCT_LIMIT = Decimal("99999.9999")  # NUMERIC(9, 4)


async def load_quotes(db: AsyncSession, symbols: set[str]) -> dict[str, Quote]:
    """Last stored quote per symbol (market data table `quotes`)."""
    if not symbols:
        return {}
    result = await db.execute(select(Quote).where(Quote.symbol.in_(symbols)))
    return {q.symbol: q for q in result.scalars().all()}


def _change_pct_for_column(value: Any) -> Decimal | None:
    """Percent change quantized to the column scale; NULL when it would overflow
    NUMERIC(9, 4) (a tiny previous close makes the ratio explode)."""
    if value is None:
        return None
    pct = quantize_to(to_decimal(value), "0.0001")
    return pct if abs(pct) <= _CHANGE_PCT_LIMIT else None


async def store_quote(db: AsyncSession, symbol: str, quote: dict[str, Any]) -> None:
    """Upsert a quote into `quotes`.

    The currency code is stored exactly as the exchange quoted it (`GBp` stays
    `GBp`) together with the matching raw price and day change, all in that one
    unit; `last_price_major` and `quote_from_row` convert at read time.
    The quote's own timestamp is kept: a cached fallback quote must not look fresh.
    """
    now = utcnow()
    as_of = quote.get("as_of") or now
    code = quote.get("quoted_currency") or quote.get("currency") or "USD"
    price = quote["quoted_price"] if quote.get("quoted_price") is not None else quote["price"]
    change = quote.get("change")
    if change is not None:
        # The quote's change is in major units; the row keeps it in the quoted unit.
        change = to_decimal(change) * normalize_currency(code)[1]
    values = {
        "symbol": symbol,
        "price": quantize_to(to_decimal(price), "0.000001"),
        "currency": code[:3],
        "change": quantize_to(to_decimal(change), "0.000001") if change is not None else None,
        "change_pct": _change_pct_for_column(quote.get("change_pct")),
        "as_of": as_of,
        "fetched_at": as_of if quote.get("quote_fetch_failed") else now,
    }
    stmt = pg_insert(Quote).values(**values)
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=[Quote.symbol], set_={k: v for k, v in values.items() if k != "symbol"}
        )
    )


def last_price_major(row: Quote | None) -> Decimal | None:
    """Stored quote price in the major currency unit (pence become pounds)."""
    if row is None:
        return None
    return normalize_price(row.price, row.currency)[0]


def quote_from_row(row: Quote, *, failed: bool) -> dict[str, Any]:
    """A quote dict (same shape `get_quote` returns) rebuilt from a stored row.

    The table keeps no name, exchange or market state, so those keys are left
    out and callers fall back to their own values. `failed` marks a stale
    fallback (live fetch failed), as opposed to a recent stored hit.
    """
    price, currency = normalize_price(row.price, row.currency)
    change = normalize_price(row.change, row.currency)[0] if row.change is not None else ZERO
    return {
        "ticker": row.symbol,
        "price": price,
        "prev_close": price - change,
        "currency": currency,
        "quoted_currency": row.currency,
        "quoted_price": row.price,
        "as_of": row.as_of,
        "change": change,
        "change_pct": row.change_pct if row.change_pct is not None else ZERO,
        "quote_fetch_failed": failed,
    }


def is_recent(fetched_at: datetime, ttl_seconds: float) -> bool:
    """True when a row fetched at `fetched_at` is younger than the TTL."""
    aware = fetched_at if fetched_at.tzinfo is not None else fetched_at.replace(tzinfo=UTC)
    return (utcnow() - aware).total_seconds() < ttl_seconds
