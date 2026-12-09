"""The portfolio's selected-holding card: one position with its numbers, price series and trades.

Numbers come from `valuation.get_portfolio` (the same valuation the portfolio page shows); the price
series from the stored daily closes (`daily_closes`, filled by the quotes job and backfilled from the
price feed on first use), so 1W, 1M, 1Y and ALL are dense without a live call (`source = closes`).
1D is intraday and comes from the feed. When neither has data the series falls back to the user's own
trade prices plus the stored quote and says so (`source = trades`, `sparse = true`).

Figures: `value`, `pnl`, `cost_basis` and `today_change` are in the base currency; the cost basis is
the historical one (what the buys cost, see `cost_basis`), so `pnl` includes the exchange effect, shown
split as `price_effect` and `currency_effect` for a foreign holding (null for one in the base currency); `last_price` and `avg_cost` stay in the instrument currency
(`currency`), as do the series closes.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Invalid, NotFound
from app.core.money import ZERO, quantize_to, to_decimal
from app.models.portfolio import StockTransaction
from app.services import colors
from app.services.market import daily_closes
from app.services.market.prices import get_history
from app.services.market.quote_store import last_price_major, load_quotes
from app.services.market.yahoo import is_valid_ticker
from app.services.portfolio import valuation
from app.services.portfolio.instrument_types import instrument_type_map
from app.services.user_time import get_base_currency, user_today

# range -> (feed range, feed interval, days back for the trade-price fallback or None = everything)
RANGES: dict[str, tuple[str, str, int | None]] = {
    "1D": ("1d", "5m", 1),
    "1W": ("5d", "30m", 7),
    "1M": ("1mo", "1d", 31),
    "1Y": ("1y", "1d", 366),
    "ALL": ("max", "1wk", None),
}
# Daily series come from stored closes: days back (None = all), the daily-point minimum before a
# series is flagged sparse (a week has five trading days).
CLOSE_DAYS: dict[str, int | None] = {"1W": 7, "1M": 31, "1Y": 366, "ALL": None}
MIN_POINTS = {"1D": 12, "1W": 4, "1M": 10, "1Y": 30, "ALL": 10}  # fewer than this is sparse
MARKER_TYPES = ("buy", "sell", "dividend")


def _marker(t: StockTransaction, base: str) -> dict[str, Any]:
    if t.type == "dividend":
        cash = t.cash_amount if t.cash_amount is not None else t.quantity * t.price
        amount, currency = cash, base if t.cash_amount is not None else t.currency
    else:
        amount, currency = t.quantity * t.price, t.currency
    return {
        "id": t.id,
        "type": t.type,
        "date": t.executed_at.date(),
        "executed_at": t.executed_at,
        "units": t.quantity,
        "price": t.price,
        "fees": t.fees,
        "amount": quantize_to(amount, "0.01"),
        "currency": currency,
    }


async def _from_closes(
    db: AsyncSession, symbol: str, currency: str, key: str, last_price: Decimal | None, today: dt.date
) -> dict[str, Any] | None:
    """The series of a daily range from `daily_closes` (backfilled on first use), or None when the
    table has nothing for the range. The live price closes the line on today when today has no row.
    The backfill runs whenever the earliest stored close is later than the start of the range."""
    days = CLOSE_DAYS[key]
    since = today - dt.timedelta(days=days) if days else None
    await daily_closes.ensure_backfilled(db, symbol, currency, since)
    await db.commit()
    stored = await daily_closes.closes_since(db, symbol, since)
    if not stored:
        return None
    points = [{"date": d.isoformat(), "close": c} for d, c in stored]
    if last_price is not None and stored[-1][0] < today:
        points.append({"date": today.isoformat(), "close": last_price})
    sparse = len(points) < MIN_POINTS[key]
    return {
        "range": key,
        "interval": "1d",
        "source": "closes",
        "sparse": sparse,
        "note": f"Only {len(points)} daily closes are stored for {key} so far." if sparse else None,
        "points": points,
    }


async def _series(
    db: AsyncSession,
    symbol: str,
    currency: str,
    key: str,
    trades: list[StockTransaction],
    last_price: Decimal | None,
    today: dt.date,
) -> dict[str, Any]:
    feed_range, interval, days = RANGES[key]
    stored: dict[str, Any] | None = None
    if key in CLOSE_DAYS:
        stored = await _from_closes(db, symbol, currency, key, last_price, today)
        if stored is not None and not stored["sparse"]:
            return stored
    history = await get_history(symbol, range=feed_range, interval=interval)
    # a sparse stored series gives way to the feed only when the feed has more to show
    if history and (stored is None or len(history) > len(stored["points"])):
        points = [{"date": h["date"], "close": to_decimal(h["close"])} for h in history]
        sparse = len(points) < MIN_POINTS[key]
        note = (
            f"The price feed has only {len(points)} points for {key}; it often has few for 1D and 1W."
            if sparse
            else None
        )
        return {
            "range": key,
            "interval": interval,
            "source": "market",
            "sparse": sparse,
            "note": note,
            "points": points,
        }
    if stored is not None:
        return stored

    since = today - dt.timedelta(days=days) if days is not None else None
    own = [
        {"date": t.executed_at.date().isoformat(), "close": t.price}
        for t in trades
        if t.type in ("buy", "sell") and (since is None or t.executed_at.date() >= since)
    ]
    if last_price is not None:
        own.append({"date": today.isoformat(), "close": last_price})
    return {
        "range": key,
        "interval": "trades",
        "source": "trades" if own else "none",
        "sparse": True,
        "note": "The price feed returned nothing; showing your trade prices and the last stored quote.",
        "points": own,
    }


def _combine(rows: list[dict[str, Any]], base: str) -> dict[str, Any]:
    """One holding can sit in several accounts: add their rows (base-currency numbers add up;
    the average cost is weighted by units and only meaningful in one currency)."""
    first = rows[0]
    units = sum((r["quantity"] for r in rows), ZERO)
    value = sum((r["market_value"] for r in rows), ZERO)
    pnl = sum((r["unrealized_pnl"] for r in rows), ZERO)
    cost = sum((r["cost_basis"] for r in rows), ZERO)
    price_parts = [r["price_effect"] for r in rows if r["price_effect"] is not None]
    currency_parts = [r["currency_effect"] for r in rows if r["currency_effect"] is not None]
    avg = sum((r["avg_cost_price"] * r["quantity"] for r in rows), ZERO) / units if units else None
    change = sum((to_decimal(r["change"]) * r["quantity"] * (r["fx_rate"] or Decimal(1)) for r in rows), ZERO)
    return {
        "position_id": first["id"],
        "name": first["name"],
        "currency": first["currency"],
        "asset_type": first["asset_type"],
        "instrument_type": first.get("instrument_type"),
        "units": units,
        "last_price": first["last_price"],
        "last_price_at": first["last_price_at"],
        "price_stale": any(r["price_stale"] for r in rows),
        "fx_unavailable": any(r["fx_unavailable"] for r in rows),
        "fx_rate": first.get("fx_rate"),
        "fx_rate_date": first.get("fx_rate_date"),
        "fx_rate_last_known": bool(first.get("fx_rate_last_known")),
        "value": value,
        "avg_cost": quantize_to(avg, "0.000001") if avg is not None else None,
        "cost_basis": cost,
        "pnl": pnl,
        "price_effect": sum(price_parts, ZERO) if price_parts else None,
        "currency_effect": sum(currency_parts, ZERO) if currency_parts else None,
        "pnl_pct": pnl / cost * 100 if cost else ZERO,
        "today_change": change,
        "today_change_pct": to_decimal(first["change_pct"]),
        "weight_pct": sum((r["weight_pct"] for r in rows), ZERO),
        "first_bought": first["first_bought"],
    }


async def holding_detail(
    db: AsyncSession,
    user_id: str,
    symbol: str,
    range_key: str,
    *,
    portfolio: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """`portfolio` is a valuation the caller already has (the portfolio route builds the first holding
    in the same request), so the positions are not valued twice."""
    ticker = symbol.upper().strip()
    if range_key not in RANGES:
        raise Invalid("range must be one of 1D, 1W, 1M, 1Y, ALL")
    if ticker == "CASH" or not is_valid_ticker(ticker):
        raise NotFound(f"Holding not found: {symbol}")

    trades = list(
        (
            await db.execute(
                select(StockTransaction)
                .where(StockTransaction.user_id == user_id, StockTransaction.symbol == ticker)
                .order_by(StockTransaction.executed_at, StockTransaction.id)
            )
        )
        .scalars()
        .all()
    )
    portfolio = portfolio if portfolio is not None else await valuation.get_portfolio(db, user_id)
    rows = [p for p in portfolio["positions"] if p["symbol"] == ticker]
    if not rows and not trades:
        raise NotFound(f"Holding not found: {symbol}")

    base = await get_base_currency(db, user_id)
    if rows:
        card = _combine(rows, base)
    else:  # fully sold: nothing held, the history is still there
        stored = (await load_quotes(db, {ticker})).get(ticker)
        currency = next((t.currency for t in reversed(trades) if t.type in ("buy", "sell")), base)
        card = {
            "position_id": None,
            "name": ticker,
            "currency": currency,
            "asset_type": "equity",
            "instrument_type": (await instrument_type_map(db, user_id, {ticker})).get(ticker),
            "units": ZERO,
            "last_price": last_price_major(stored),
            "last_price_at": stored.as_of.isoformat() if stored else None,
            "price_stale": False,
            "fx_unavailable": False,
            "value": ZERO,
            "avg_cost": None,
            "cost_basis": ZERO,
            "pnl": ZERO,
            "price_effect": None,
            "currency_effect": None,
            "pnl_pct": ZERO,
            "today_change": ZERO,
            "today_change_pct": ZERO,
            "weight_pct": ZERO,
            "first_bought": next((t.executed_at.isoformat() for t in trades if t.type == "buy"), None),
        }

    hues = await colors.ensure_holding_colors(db, user_id, [ticker])
    await db.commit()
    markers = [_marker(t, base) for t in trades if t.type in MARKER_TYPES]
    dividends = sum((t.cash_amount or ZERO for t in trades if t.type == "dividend"), ZERO)
    return {
        "symbol": ticker,
        "base_currency": base,
        "color_index": hues[ticker],
        "closed": not rows,
        **card,
        "dividends_total": dividends,
        "series": await _series(
            db, ticker, card["currency"], range_key, trades, card["last_price"], await user_today(db, user_id)
        ),
        "trades": markers,
        "warnings": portfolio.get("warnings", []),
    }
