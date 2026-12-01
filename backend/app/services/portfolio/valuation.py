"""Portfolio valuation: live prices, base-currency conversion, staleness, warnings.

Currency rules (one place, every portfolio figure follows them):
- Prices, average cost and quantities stay in the instrument currency (`currency`, `last_price`,
  `avg_cost_price`). Every figure called `market_value`, `unrealized_pnl`, `total_*`, `cost_basis`
  and `today_change` is in the user's base currency.
- Conversion uses ONE rate per currency per request: the spot rate of the Yahoo pair `XXXYYY=X`
  (`market.currency.get_fx_rate`, cached five minutes, the reverse pair inverted when only that one
  is listed). When it is unavailable the last rate this process knew is used with a warning; a
  currency never known is left out of the totals with a warning, never treated as 1.0.
- The cost basis is what the holding cost in the base currency on the day of each buy (the trade's
  recorded cash effect, else the buy day's rate; average cost method, see `cost_basis`). Profit is
  the value now minus that cost, so it contains the exchange effect: `price_effect` (price change at
  the rate of the purchase) and `currency_effect` (rate change on the value now) split it for a
  holding in a foreign currency. A position whose quantity no longer matches its trade log (edited
  by hand) falls back to its average cost price at the current rate. The headline, the holding card
  and `value-timeline` therefore agree.
- `total_value` is the holdings only; the cash balance is reported beside it (`cash_balance`) and
  snapshots, the timeline and the page headline are holdings plus cash.

Reading the portfolio never writes a snapshot; `snapshots.write_snapshot` does
that, called by a job. Quotes are refreshed into the `quotes` table as a side
effect of pricing, which is market data, not user data.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.money import ZERO, quantize_to, to_decimal
from app.models.portfolio import StockPosition, StockTransaction, SymbolClassification
from app.services import colors
from app.services.market import daily_closes
from app.services.market.currency import get_cached_fx_rate, get_fx_rate, normalize_currency
from app.services.market.prices import get_history, get_quotes_batch
from app.services.market.quote_store import last_price_major, load_quotes
from app.services.portfolio import cost_basis
from app.services.portfolio.instrument_types import instrument_type_map
from app.services.user_time import get_base_currency, user_today

# A position is flagged `price_stale` when its live quote fetch failed *this
# request* AND the last successfully-fetched price is older than this.
STALE_PRICE_THRESHOLD = timedelta(minutes=15)


def _as_aware_utc(dt: datetime | None) -> datetime | None:
    """Some DB drivers hand back naive datetimes for a DateTime(timezone=True)
    column even though we always write UTC-aware values. Normalize before
    comparing against an aware "now": otherwise a naive/aware subtraction raises
    TypeError and would take down the whole portfolio response."""
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


async def _classification_map(db: AsyncSession, user_id: str, symbols: set[str]) -> dict[str, str]:
    if not symbols:
        return {}
    result = await db.execute(
        select(SymbolClassification).where(
            and_(
                SymbolClassification.user_id == user_id,
                SymbolClassification.symbol.in_(symbols),
            )
        )
    )
    return {r.symbol: r.asset_type for r in result.scalars().all()}


async def _price_stock_positions(
    db: AsyncSession, stock_positions: Sequence[StockPosition], classifications: dict[str, str]
) -> tuple[dict[str, dict[str, Any]], set[str], list[str]]:
    """Refresh live quotes into the `quotes` table (successful fetches only: a
    failed fetch this request never bumps `as_of`, so staleness stays honest).

    Positions classified "private" (no public listing, e.g. pre-IPO shares)
    are permanently unpriceable: they're skipped from the quote batch
    entirely and never contribute to failed_symbols, so they don't trigger
    a "Live price refresh failed" warning on every load. Their market value
    keeps using the stored quote or avg_cost_price as-is.

    Returns (quotes, failed_symbols, warnings).
    """
    quotes: dict[str, dict[str, Any]] = {}
    failed_symbols: set[str] = set()
    warnings: list[str] = []

    priceable = [p for p in stock_positions if classifications.get(p.symbol) != "private"]

    if priceable:
        tickers = list({p.symbol for p in priceable})
        # get_quotes_batch upserts the successful fetches into `quotes`.
        quotes = await get_quotes_batch(tickers, db=db)

        for p in priceable:
            q = quotes.get(p.symbol)
            if not q or q.get("quote_fetch_failed"):
                failed_symbols.add(p.symbol)
        await db.commit()

    if failed_symbols:
        warnings.append(
            f"Live price refresh failed for {', '.join(sorted(failed_symbols))}, "
            f"showing the last known price instead."
        )

    return quotes, failed_symbols, warnings


def _price_currencies(
    positions: Sequence[StockPosition], quotes: dict[str, dict[str, Any]], stored: dict[str, Any]
) -> dict[str, str]:
    """The currency each position's last price is in: the quote's (major unit), else the position's."""
    out: dict[str, str] = {}
    for p in positions:
        live = quotes.get(p.symbol)
        row = stored.get(p.symbol)
        if live and live.get("currency"):
            out[p.symbol] = normalize_currency(str(live["currency"]))[0]
        elif row is not None and row.currency:
            out[p.symbol] = normalize_currency(row.currency)[0]
        else:
            out[p.symbol] = p.currency
    return out


async def _fx_rates_for_positions(
    stock_positions: Sequence[StockPosition], base: str
) -> tuple[dict[str, Decimal], set[str], list[str]]:
    """Resolve base-currency FX rates for every currency in use. Never silently
    defaults a missing rate to 1.0: falls back to the last known cached
    rate (with a warning), or, if we've never known this rate, excludes
    that currency's positions from CHF totals (with a warning naming them).

    Returns (fx_rates, currencies_excluded_from_totals, warnings).
    """
    fx_rates: dict[str, Decimal] = {}
    excluded_currencies: set[str] = set()
    warnings: list[str] = []

    currencies_needed = {p.currency for p in stock_positions if p.currency != base}
    for ccy in currencies_needed:
        rate = await get_fx_rate(ccy, base)
        if rate is not None:
            fx_rates[ccy] = to_decimal(rate)
            continue

        stale_rate = get_cached_fx_rate(ccy, base)
        if stale_rate is not None:
            fx_rates[ccy] = to_decimal(stale_rate)
            warnings.append(f"Live {ccy}→{base} exchange rate lookup failed, using the last known rate.")
        else:
            excluded_currencies.add(ccy)
            affected = sorted({p.symbol for p in stock_positions if p.currency == ccy})
            warnings.append(
                f"No {ccy}→{base} exchange rate available, "
                f"{', '.join(affected)} excluded from {base} totals until it's back."
            )

    return fx_rates, excluded_currencies, warnings


def _effects(
    p: StockPosition,
    last: Decimal | None,
    cost: Decimal,
    pnl: Decimal,
    base: str,
    unavailable: bool,
) -> tuple[Decimal | None, Decimal | None]:
    """Split a foreign holding's profit: the price change valued at the rate of the purchase, and
    the rest, which is the exchange rate moving on the value now. None for a holding in the base
    currency (it has no currency effect) or without a usable rate."""
    native_cost = p.avg_cost_price * p.quantity
    if p.currency == base or unavailable or not native_cost or not cost:
        return None, None
    rate_at_cost = cost / native_cost
    price = ((last if last is not None else p.avg_cost_price) - p.avg_cost_price) * p.quantity * rate_at_cost
    return price, pnl - price


async def build_holdings_payload(
    db: AsyncSession, user_id: str, positions: Sequence[StockPosition]
) -> dict[str, Any]:
    """Shared valuation core for the private dashboard and the public share
    view: live prices, base-currency conversion, staleness, asset-type, warnings.
    Does NOT persist a snapshot or compute net_deposits: callers that need
    those (the private view) add them on top.
    """
    stock_positions = [p for p in positions if p.symbol != "CASH"]
    # One CASH position per account, each already in the base currency.
    cash_balance = sum((p.quantity for p in positions if p.symbol == "CASH"), ZERO)
    base = await get_base_currency(db, user_id)

    if not stock_positions:
        return {
            "total_value": ZERO,
            "total_cost": ZERO,
            "total_pnl": ZERO,
            "total_pnl_pct": ZERO,
            "cash_balance": cash_balance,
            "fx_rates": {},
            "positions": [],
            "warnings": [],
        }

    # Classifications are loaded up front (not after pricing) so
    # _price_stock_positions can skip the quote fetch for "private" positions
    # entirely, instead of fetching and then discarding a failed result.
    classifications = await _classification_map(db, user_id, {p.symbol for p in stock_positions})

    instrument_types = await instrument_type_map(db, user_id, {p.symbol for p in stock_positions})

    quotes, failed_symbols, price_warnings = await _price_stock_positions(
        db, stock_positions, classifications
    )
    stored = await load_quotes(db, {p.symbol for p in stock_positions})
    price_ccy = _price_currencies(stock_positions, quotes, stored)
    # Rates for the currencies of the prices as well: a broker can name another currency for the
    # instrument than the listing the price feed quotes (a USD fund quoted in CHF on SIX).
    rate_positions = [
        *stock_positions,
        *(SimpleNamespace(symbol=p.symbol, currency=price_ccy[p.symbol]) for p in stock_positions),
    ]
    fx_rates, excluded_currencies, fx_warnings = await _fx_rates_for_positions(
        rate_positions,  # type: ignore[arg-type]
        base,
    )
    warnings = [*price_warnings, *fx_warnings]

    def to_base(amount: Decimal, ccy: str) -> Decimal | None:
        if ccy == base:
            return amount
        if ccy in excluded_currencies:
            return None
        return amount * fx_rates.get(ccy, Decimal(1))

    def price_now(p: StockPosition) -> Decimal | None:
        live = quotes.get(p.symbol)
        return to_decimal(live["price"]) if live else last_price_major(stored.get(p.symbol))

    historic_cost = await cost_basis.position_bases(db, user_id, stock_positions, base, fx_rates)
    valued = []
    for p in stock_positions:
        last_price = price_now(p)
        mv = (
            to_base(last_price * p.quantity, price_ccy[p.symbol])
            if last_price is not None
            else to_base(p.avg_cost_price * p.quantity, p.currency)
        )
        cost = (
            historic_cost[p.id]
            if p.id in historic_cost and p.currency not in excluded_currencies
            else to_base(p.avg_cost_price * p.quantity, p.currency)
        )
        valued.append((p, mv, cost))

    total_value = sum((mv for _, mv, _ in valued if mv is not None), ZERO)
    total_cost = sum((cost for _, _, cost in valued if cost is not None), ZERO)
    total_pnl = total_value - total_cost
    total_pnl_pct = (total_pnl / total_cost * 100) if total_cost else ZERO

    # Trade history for "bought on" dates
    trade_dates: dict[str, dict[str, Any]] = {}
    trade_result = await db.execute(
        select(
            StockTransaction.symbol,
            func.min(StockTransaction.executed_at).label("first_buy"),
            func.count(StockTransaction.id).label("trade_count"),
        )
        .where(and_(StockTransaction.user_id == user_id, StockTransaction.type == "buy"))
        .group_by(StockTransaction.symbol)
    )
    for r in trade_result.all():
        trade_dates[r.symbol] = {
            "first_buy": r.first_buy.isoformat() if r.first_buy else None,
            "trades": r.trade_count,
        }

    # Last-week sparkline: the stored daily closes first, the live feed only when the table has none.
    sparklines: dict[str, list[Decimal]] = {}
    week_ago = (await user_today(db, user_id)) - timedelta(days=7)
    for p in stock_positions:
        week = [c for _, c in await daily_closes.closes_since(db, p.symbol, week_ago)]
        if len(week) < 2:
            hist = await get_history(p.symbol, range="5d", interval="1d")
            week = [to_decimal(h["close"]) for h in hist]
        if week:
            sparklines[p.symbol] = week

    now = utcnow()
    pos_list = []
    for p, mv_base, cost_base in valued:
        q_data = quotes.get(p.symbol, {})
        fx = fx_rates.get(price_ccy[p.symbol], Decimal(1))
        td = trade_dates.get(p.symbol, {})
        fx_unavailable = mv_base is None
        mv_base = mv_base or ZERO
        last = price_now(p)
        cost_now = cost_base or ZERO
        pnl_base = mv_base - cost_now if not fx_unavailable else ZERO
        price_effect, currency_effect = _effects(
            p, last, cost_now, pnl_base, base, fx_unavailable or price_ccy[p.symbol] != p.currency
        )
        stored_row = stored.get(p.symbol)
        last_price_at = _as_aware_utc(stored_row.as_of) if stored_row else None
        is_stale = p.symbol in failed_symbols and (
            last_price_at is None or (now - last_price_at) > STALE_PRICE_THRESHOLD
        )
        pos_list.append(
            {
                "id": p.id,
                "symbol": p.symbol,
                "name": q_data.get("name", p.name),
                "quantity": p.quantity,
                "avg_cost_price": (
                    p.avg_cost_price
                    if price_ccy[p.symbol] == p.currency
                    else quantize_to(cost_now / (p.quantity * fx), "0.000001")
                    if p.quantity and fx
                    else p.avg_cost_price
                ),
                "currency": price_ccy[p.symbol],
                "fx_rate": fx if price_ccy[p.symbol] != base else None,
                "last_price": last,
                "last_price_at": last_price_at.isoformat() if last_price_at else None,
                "change": to_decimal(q_data.get("change", 0)),
                "change_pct": to_decimal(q_data.get("change_pct", 0)),
                "market_value": mv_base,
                "cost_basis": cost_now,
                "unrealized_pnl": pnl_base,
                "price_effect": price_effect,
                "currency_effect": currency_effect,
                "pnl_pct": pnl_base / cost_now * 100 if cost_now else ZERO,
                "weight_pct": (mv_base / total_value * 100) if total_value else ZERO,
                "first_bought": td.get("first_buy"),
                "trade_count": td.get("trades", 0),
                "earnings_date": None,
                "sparkline": sparklines.get(p.symbol, []),
                "asset_type": classifications.get(p.symbol, "equity"),
                "instrument_type": instrument_types.get(p.symbol),
                "price_stale": is_stale,
                "fx_unavailable": fx_unavailable,
                "manual_price": classifications.get(p.symbol) == "private",
            }
        )

    return {
        "total_value": total_value,
        "total_cost": total_cost,
        "total_pnl": total_pnl,
        "total_pnl_pct": total_pnl_pct,
        "cash_balance": cash_balance,
        "fx_rates": {k: quantize_to(v, "0.0001") for k, v in fx_rates.items()},
        "positions": sorted(pos_list, key=lambda p: p["market_value"], reverse=True),
        "warnings": warnings,
    }


async def get_portfolio(db: AsyncSession, user_id: str) -> dict[str, Any]:
    """Positions with live prices and base-currency totals. Persists refreshed
    quotes into `quotes`; writes no snapshot (see snapshots.write_snapshot)."""
    result = await db.execute(select(StockPosition).where(StockPosition.user_id == user_id))
    positions = result.scalars().all()

    base = await get_base_currency(db, user_id)

    if not positions:
        return {
            "total_value": ZERO,
            "total_cost": ZERO,
            "total_pnl": ZERO,
            "total_pnl_pct": ZERO,
            "cash_balance": ZERO,
            "net_deposits": ZERO,
            "invested": ZERO,
            "base_currency": base,
            "fx_rates": {},
            "positions_count": 0,
            "positions": [],
            "warnings": [],
        }

    payload = await build_holdings_payload(db, user_id, positions)
    hues = await colors.ensure_holding_colors(db, user_id, [p["symbol"] for p in payload["positions"]])
    for row in payload["positions"]:
        row["color_index"] = hues.get(row["symbol"])
    await db.commit()

    # Net deposits (all-time): CASH deposits minus withdrawals. This is the
    # denominator for true all-time P&L: market-value-of-stocks + cash minus
    # the money the user actually put in. Reading from cost-basis would
    # under-report P&L when realised gains have already been booked to cash.
    dep_result = await db.execute(
        select(func.coalesce(func.sum(StockTransaction.quantity), 0)).where(
            and_(
                StockTransaction.user_id == user_id,
                StockTransaction.symbol == "CASH",
                StockTransaction.type == "deposit",
            )
        )
    )
    wd_result = await db.execute(
        select(func.coalesce(func.sum(StockTransaction.quantity), 0)).where(
            and_(
                StockTransaction.user_id == user_id,
                StockTransaction.symbol == "CASH",
                StockTransaction.type == "withdrawal",
            )
        )
    )
    net_deposits = to_decimal(dep_result.scalar()) - to_decimal(wd_result.scalar())
    # Money put in: deposits plus what buys booked without a cash effect cost from outside (the same
    # rule as the value timeline), so such a buy is not counted as profit.
    outside = await cost_basis.user_outside_funding(
        db, user_id, base, {c: to_decimal(r) for c, r in payload["fx_rates"].items()}
    )

    return {
        **payload,
        "net_deposits": net_deposits,
        "invested": net_deposits + outside,
        "base_currency": base,
        "positions_count": len(payload["positions"]),
    }
