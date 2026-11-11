"""Day-by-day portfolio value rebuilt from the trade log and historical prices."""

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to, to_decimal
from app.models.portfolio import StockTransaction
from app.services.market.currency import get_cached_fx_rate, get_fx_rate, normalize_currency
from app.services.market.prices import get_history
from app.services.user_time import get_base_currency, user_today


async def build_value_timeline(db: AsyncSession, user_id: str) -> list[dict[str, Any]]:
    """Build day-by-day portfolio value from actual transactions + historical
    prices. Shared by the private dashboard timeline and the public share
    timeline."""
    # Get all trades ordered by date
    result = await db.execute(
        select(StockTransaction)
        .where(StockTransaction.user_id == user_id)
        .order_by(StockTransaction.executed_at)
    )
    all_trades = result.scalars().all()

    if not all_trades:
        return []

    # Collect unique stock symbols (exclude CASH)
    symbols = list({t.symbol for t in all_trades if t.symbol != "CASH"})

    # Fetch historical prices for each symbol from first trade date
    first_date = all_trades[0].executed_at.date()
    base = await get_base_currency(db, user_id)
    days_needed = ((await user_today(db, user_id)) - first_date).days + 1
    if days_needed < 30:
        yf_range = "1mo"
    elif days_needed < 90:
        yf_range = "3mo"
    elif days_needed < 180:
        yf_range = "6mo"
    elif days_needed < 365:
        yf_range = "1y"
    elif days_needed < 730:
        yf_range = "2y"
    else:
        yf_range = "5y"

    # symbol -> {date_str -> close_price}
    price_history: dict[str, dict[str, Decimal]] = {}
    # symbol -> currency (for FX conversion)
    symbol_currency: dict[str, str] = {}
    for sym in symbols:
        hist = await get_history(sym, range=yf_range, interval="1d")
        if hist:
            price_history[sym] = {h["date"]: to_decimal(h["close"]) for h in hist}

    # Collect unique trade currencies and prefetch FX rates to the base currency.
    # Currencies are normalized to their major unit first: a GBp (pence)
    # trade must be divided by 100 and converted at the GBP rate, otherwise
    # a 3322.50-GBp Shell buy books as 3322.50 POUNDS and craters the
    # timeline's cash balance by 100x the real amount.
    # (Cash position is base-currency denominated; stock trades may be in any currency)
    trade_currencies: set[str] = {normalize_currency(t.currency)[0] for t in all_trades if t.symbol != "CASH"}
    for t in all_trades:
        if t.symbol != "CASH":
            symbol_currency[t.symbol] = t.currency
    fx_rates: dict[str, Decimal] = {}
    for ccy in trade_currencies:
        rate = await get_fx_rate(ccy, base)
        if rate is None:
            rate = get_cached_fx_rate(ccy, base)
        if rate is not None:
            fx_rates[ccy] = to_decimal(rate)

    def _to_base(amount: Decimal, ccy: str) -> Decimal:
        # This is a historical timeline reconstruction, not the live totals
        # guarded by get_portfolio()'s warnings contract; a 1x fallback here
        # only bites if we've *never* known this currency's rate at all.
        major, divisor = normalize_currency(ccy)
        return amount / divisor * fx_rates.get(major, Decimal(1))

    # Collect all unique dates from price history
    all_dates: set[str] = set()
    for prices in price_history.values():
        all_dates.update(prices.keys())
    # Also add trade dates
    for t in all_trades:
        all_dates.add(t.executed_at.date().isoformat())

    if not all_dates:
        return []

    # Price history can reach further back than the account: dates before
    # the first trade would just chart a meaningless flat zero tail.
    first_date_iso = first_date.isoformat()
    sorted_dates = sorted(d for d in all_dates if d >= first_date_iso)

    # Walk through dates, building cumulative positions (all values in the base currency)
    holdings: dict[str, Decimal] = {}  # symbol -> quantity
    cash = ZERO  # base-currency cash balance
    net_deposits = ZERO  # cumulative deposits minus withdrawals (base currency)
    trade_idx = 0
    # Most recent trade price per symbol: the valuation fallback for symbols
    # with no fetchable price history (in the symbol's trade currency).
    last_trade_price: dict[str, Decimal] = {}

    timeline = []
    for d in sorted_dates:
        # Apply all trades on or before this date
        while trade_idx < len(all_trades):
            t = all_trades[trade_idx]
            td = t.executed_at.date().isoformat()
            if td > d:
                break

            if t.symbol == "CASH":
                # CASH deposits/withdrawals are already base-currency denominated
                if t.type == "deposit":
                    cash += t.quantity
                    net_deposits += t.quantity
                elif t.type == "withdrawal":
                    cash -= t.quantity
                    net_deposits -= t.quantity
            elif t.type == "buy":
                cost_base = _to_base(t.quantity * t.price + t.fees, t.currency)
                holdings[t.symbol] = holdings.get(t.symbol, ZERO) + t.quantity
                cash -= cost_base
                last_trade_price[t.symbol] = t.price
            elif t.type == "sell":
                proceeds_base = _to_base(t.quantity * t.price - t.fees, t.currency)
                holdings[t.symbol] = max(ZERO, holdings.get(t.symbol, ZERO) - t.quantity)
                cash += proceeds_base
                last_trade_price[t.symbol] = t.price

            trade_idx += 1

        # Calculate portfolio value on this date (all in the base currency)
        total_value = cash
        for sym, qty in holdings.items():
            if qty <= 0:
                continue
            # Find price on this date (or most recent before)
            prices = price_history.get(sym, {})
            price = prices.get(d)
            if price is None:
                # Find the most recent price before this date
                prev_dates = [pd for pd in sorted(prices.keys()) if pd <= d]
                # No history at all (unlisted symbol, failed fetch): fall
                # back to the most recent trade price instead of valuing the
                # holding at 0, which used to crater the chart.
                price = prices[prev_dates[-1]] if prev_dates else last_trade_price.get(sym, ZERO)
            # Historical price is in stock's native currency; convert using the current FX rate
            # (Using current FX rate as a simplification; historical FX rates are out of scope)
            sym_ccy = symbol_currency.get(sym, "USD")
            total_value += _to_base(qty * price, sym_ccy)

        # Find trades on this date for markers
        day_trades = [
            {"symbol": t.symbol, "type": t.type, "quantity": t.quantity, "price": t.price}
            for t in all_trades
            if t.executed_at.date().isoformat() == d
        ]

        timeline.append(
            {
                "date": d,
                "value": quantize_to(total_value, "0.01"),
                "cost": quantize_to(net_deposits, "0.01"),
                "pnl": quantize_to(total_value - net_deposits, "0.01"),
                "trades": day_trades if day_trades else None,
            }
        )

    return timeline
