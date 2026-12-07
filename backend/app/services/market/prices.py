"""Stock prices via Yahoo Finance (no API key): quotes, batches, history.

Quotes are cached in memory for a few seconds and, when a database session is
passed, also in the `quotes` table so the last known price survives a restart.
"""

import asyncio
import logging
import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.money import quantize_to, to_decimal
from app.services.market.currency import normalize_currency, normalize_price
from app.services.market.quote_store import is_recent, load_quotes, quote_from_row, store_quote
from app.services.market.yahoo import chart_get, describe_error, is_valid_ticker

logger = logging.getLogger(__name__)

# In-memory cache: ticker -> {data, fetched_at}
_price_cache: dict[str, dict[str, Any]] = {}
CACHE_TTL = 30  # 30 seconds: frequent enough for live feel without hammering Yahoo


def _previous_session_close(meta: dict[str, Any], closes: list[Any] | None) -> Decimal:
    """The close of the session before the last one in the chart.

    `chartPreviousClose` is the close BEFORE the chart's range, so on a five-day chart it is a
    week old and the "day" change would be a five-day change. The daily closes name the real
    previous session; the meta fields are only the fallback when there is one session or none.
    """
    sessions = [c for c in (closes or []) if c is not None]
    if len(sessions) >= 2:
        return to_decimal(sessions[-2])
    return to_decimal(meta.get("previousClose") or meta.get("chartPreviousClose") or 0)


def _parse_quote(ticker: str, meta: dict[str, Any], closes: list[Any] | None = None) -> dict[str, Any]:
    raw_ccy = meta["currency"]
    raw_price = to_decimal(meta["regularMarketPrice"])
    raw_prev = _previous_session_close(meta, closes)

    # Normalize subunit currencies (e.g. GBp pence -> GBP, divide price by 100)
    price, currency = normalize_price(raw_price, raw_ccy)
    prev_close, _ = normalize_price(raw_prev, raw_ccy)
    if raw_ccy != currency:
        logger.info(
            "Normalized %s currency %s -> %s (price %s -> %s)", ticker, raw_ccy, currency, raw_price, price
        )

    change = price - prev_close
    traded = meta.get("regularMarketTime")
    return {
        "ticker": ticker,
        "price": price,
        "prev_close": prev_close,
        # Major-unit currency; the code exactly as the exchange quoted it
        # (e.g. "GBp") and the matching raw price are kept alongside.
        "currency": currency,
        "quoted_currency": raw_ccy,
        "quoted_price": raw_price,
        "as_of": utcnow(),
        # When the last trade happened (the market's clock, not ours) and the exchange's UTC offset:
        # what the day's close is dated by, so a quote fetched on a weekend belongs to Friday.
        "market_time": datetime.fromtimestamp(traded, tz=UTC) if isinstance(traded, int | float) else None,
        "exchange_gmtoffset": int(meta.get("gmtoffset") or 0),
        "name": meta.get("shortName", ticker),
        "exchange": meta.get("exchangeName", ""),
        "market_state": meta.get("marketState", ""),
        "change": change,
        "change_pct": (change / prev_close * 100) if prev_close else Decimal(0),
        # Fresh, successful fetch this request, not a stale fallback.
        "quote_fetch_failed": False,
    }


async def _fetch_live_quote(ticker: str) -> dict[str, Any] | None:
    """One live Yahoo fetch; None (logged) on any failure."""
    try:
        resp = await chart_get(ticker, {"interval": "1d", "range": "5d"})
        if resp.status_code != 200:
            logger.warning("Yahoo quote failed for %s: %s", ticker, resp.status_code)
            return None
        result = resp.json()["chart"]["result"][0]
        quote = (result.get("indicators") or {}).get("quote") or [{}]
        return _parse_quote(ticker, result["meta"], quote[0].get("close"))
    except Exception as e:
        logger.error("Yahoo quote error for %s: %s", ticker, describe_error(e))
        return None


async def get_quote(
    ticker: str, cache_ttl: int | None = None, *, db: AsyncSession | None = None
) -> dict[str, Any] | None:
    """Get current price + metadata for a ticker. Optional cache_ttl override.

    With `db`, a recent row in `quotes` counts as a cache hit, the last stored
    row is the stale fallback after a failed fetch, and a successful fetch is
    upserted (flushed, not committed: the caller owns the transaction).
    """
    if not is_valid_ticker(ticker):
        logger.warning("Rejected invalid ticker format")
        return None
    ttl = cache_ttl if cache_ttl is not None else CACHE_TTL
    cached = _price_cache.get(ticker)
    if cached and time.time() - cached["fetched_at"] < ttl:
        data: dict[str, Any] = cached["data"]
        return data

    stored = (await load_quotes(db, {ticker})).get(ticker) if db is not None else None
    if stored is not None and is_recent(stored.fetched_at, ttl):
        return quote_from_row(stored, failed=False)

    fresh = await _fetch_live_quote(ticker)
    if fresh is not None:
        _price_cache[ticker] = {"data": fresh, "fetched_at": time.time()}
        if db is not None:
            await store_quote(db, ticker, fresh)
        return fresh
    return _stale_fallback(ticker, stored)


def _stale_fallback(ticker: str, stored: Any) -> dict[str, Any] | None:
    """The last known quote flagged as failed, so callers can be honest that
    *this request's* live fetch failed instead of treating it as fresh."""
    cached = _price_cache.get(ticker)
    if cached:
        return {**cached["data"], "quote_fetch_failed": True}
    if stored is not None:
        return quote_from_row(stored, failed=True)
    return None


async def get_quotes_batch(
    tickers: list[str], cache_ttl: int | None = None, *, db: AsyncSession | None = None
) -> dict[str, dict[str, Any]]:
    """Get quotes for multiple tickers. Returns ticker -> quote dict.

    Live fetches run concurrently (the shared client bounds them to 4 in
    flight). With `db`, recent rows in `quotes` are served without HTTP, a
    failed fetch falls back to the stored row (flagged stale) and fresh quotes
    are upserted. One session, so the table is read once up front and written
    once at the end, never from the concurrent tasks.
    """
    ttl = cache_ttl if cache_ttl is not None else CACHE_TTL
    unique = list(dict.fromkeys(tickers))
    stored = await load_quotes(db, set(unique)) if db is not None else {}

    results: dict[str, dict[str, Any]] = {}
    to_fetch: list[str] = []
    for t in unique:
        row = stored.get(t)
        cached = _price_cache.get(t)
        memory_fresh = cached is not None and time.time() - cached["fetched_at"] < ttl
        if is_valid_ticker(t) and not memory_fresh and row is not None and is_recent(row.fetched_at, ttl):
            results[t] = quote_from_row(row, failed=False)
        else:
            to_fetch.append(t)

    fetched = await asyncio.gather(*(get_quote(t, cache_ttl=cache_ttl) for t in to_fetch))
    for t, quote in zip(to_fetch, fetched, strict=True):
        if quote is None and stored.get(t) is not None:
            quote = quote_from_row(stored[t], failed=True)
        if quote is None:
            continue
        results[t] = quote
        if db is not None and not quote.get("quote_fetch_failed"):
            await store_quote(db, t, quote)
    return results


async def get_history(ticker: str, range: str = "1y", interval: str = "1d") -> list[dict[str, Any]]:
    """Get historical prices.

    range: 1d, 5d, 1mo, 3mo, 6mo, 1y, 2y, 5y, max
    interval: 1m, 5m, 15m, 1d, 1wk, 1mo
    """
    if not is_valid_ticker(ticker):
        logger.warning("Rejected invalid ticker format")
        return []
    try:
        resp = await chart_get(ticker, {"interval": interval, "range": range}, timeout_s=15)
        if resp.status_code != 200:
            return []

        result = resp.json()["chart"]["result"][0]
        raw_ccy = result["meta"].get("currency", "USD")
        timestamps = result.get("timestamp", [])
        closes = result["indicators"]["quote"][0].get("close", [])

        # Normalize subunit currency for historical closes (e.g. GBp pence -> GBP)
        _, divisor = normalize_currency(raw_ccy)

        # Richer date format for intraday intervals so multiple points per day are distinct
        is_intraday = (interval.endswith("m") and not interval.endswith("mo")) or interval.endswith("h")
        fmt = "%Y-%m-%d %H:%M" if is_intraday else "%Y-%m-%d"
        history = []
        for i, ts in enumerate(timestamps):
            if i < len(closes) and closes[i] is not None:
                history.append(
                    {
                        "date": datetime.fromtimestamp(ts, tz=UTC).strftime(fmt),
                        "close": quantize_to(to_decimal(closes[i]) / divisor, "0.0001"),
                    }
                )
        return history
    except Exception as e:
        logger.error("Yahoo history error for %s: %s", ticker, describe_error(e))
        return []
