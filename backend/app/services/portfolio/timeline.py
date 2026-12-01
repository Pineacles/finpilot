"""Day-by-day portfolio value rebuilt from the trade log and historical prices.

Value is holdings plus cash, the same quantity the portfolio page shows as its total (see
`valuation`). Cash moves only by what each trade recorded as its cash effect (`cash_amount`, in the
base currency at the rate of the booking): a trade booked without touching cash (no `cash_amount`)
neither spends nor earns cash. The money put in (`cost`) is the net cash deposits plus the base-currency
cost of such trades, so `pnl = value - cost` is what the portfolio earned, never the purchase price
itself. Holdings are valued at that day's rate and that day's stored or fetched close."""

from collections import defaultdict
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to, to_decimal
from app.models.portfolio import StockTransaction
from app.services.market import daily_closes
from app.services.market.currency import get_cached_fx_rate, get_fx_rate, normalize_currency
from app.services.market.fx_history import DatedSeries, get_fx_history
from app.services.market.prices import get_history
from app.services.market.quote_store import load_quotes
from app.services.user_time import get_base_currency, user_today

_CASH_TYPES = ("dividend", "fee", "interest")


class Fx:
    """Converts to the base currency at each date's rate and remembers when it had to fall back."""

    def __init__(self, base: str, history: dict[str, DatedSeries], current: dict[str, Decimal]) -> None:
        self.base = base
        self.history = history
        self.current = current
        self.fallback = False

    def to_base(self, amount: Decimal, ccy: str, day: str) -> Decimal:
        major, divisor = normalize_currency(ccy)
        if major == self.base:
            return amount / divisor
        series = self.history.get(major)
        rate, exact = series.at(day) if series else (None, False)
        if rate is None:
            rate, exact = self.current.get(major, Decimal(1)), False
        if not exact:
            self.fallback = True
        return amount / divisor * rate


def history_range(days_needed: int) -> str:
    for limit, name in ((30, "1mo"), (90, "3mo"), (180, "6mo"), (365, "1y"), (730, "2y")):
        if days_needed < limit:
            return name
    return "5y"


async def _current_rate(ccy: str, base: str) -> Decimal | None:
    rate = await get_fx_rate(ccy, base)
    if rate is None:
        rate = get_cached_fx_rate(ccy, base)
    return to_decimal(rate) if rate is not None else None


async def build_fx(base: str, currencies: set[str], yf_range: str) -> Fx:
    history: dict[str, DatedSeries] = {}
    current: dict[str, Decimal] = {}
    for ccy in sorted(currencies - {base}):
        data = await get_fx_history(ccy, base, yf_range)
        if data:
            history[ccy] = DatedSeries(data)
        rate = await _current_rate(ccy, base)
        if rate is not None:
            current[ccy] = rate
    return Fx(base, history, current)


async def build_value_timeline(db: AsyncSession, user_id: str) -> list[dict[str, Any]]:
    """Build day-by-day portfolio value from actual transactions + historical
    prices, converting each date at that date's exchange rate. A point whose
    conversion used a nearer-earlier or the current rate carries `fx_fallback`.
    Shared by the private dashboard timeline and the public share timeline."""
    result = await db.execute(
        select(StockTransaction)
        .where(StockTransaction.user_id == user_id)
        .order_by(StockTransaction.executed_at)
    )
    all_trades = list(result.scalars().all())
    if not all_trades:
        return []

    by_day: dict[str, list[StockTransaction]] = defaultdict(list)
    for t in all_trades:
        by_day[t.executed_at.date().isoformat()].append(t)

    base = await get_base_currency(db, user_id)
    first_date = all_trades[0].executed_at.date()
    days_needed = ((await user_today(db, user_id)) - first_date).days + 1
    yf_range = history_range(days_needed)

    symbols = {t.symbol for t in all_trades if t.symbol != "CASH"}
    price_history: dict[str, DatedSeries] = {}
    for sym in symbols:
        # Stored closes first, the live feed on top (it wins on a shared day): a symbol the feed does
        # not know (private, delisted, demo) still has its stored series.
        merged = {d.isoformat(): c for d, c in await daily_closes.closes_since(db, sym, first_date)}
        merged.update(
            {h["date"]: to_decimal(h["close"]) for h in await get_history(sym, range=yf_range, interval="1d")}
        )
        if merged:
            price_history[sym] = DatedSeries(merged)

    symbol_currency = {t.symbol: t.currency for t in all_trades if t.symbol != "CASH"}
    # The closes are in the currency the feed quotes (a USD fund can be quoted in CHF on SIX), which
    # may differ from the one the broker named on the trade.
    for sym, row in (await load_quotes(db, set(price_history))).items():
        if row.currency and sym in symbol_currency:
            symbol_currency[sym] = normalize_currency(row.currency)[0]
    # Subunit codes (GBp) are normalized to their major currency inside `Fx`: a pence trade
    # must be divided by 100 and converted at the GBP rate.
    fx = await build_fx(base, {normalize_currency(c)[0] for c in symbol_currency.values()}, yf_range)

    all_dates = set(by_day)
    for series in price_history.values():
        all_dates.update(series.dates)
    # Price history can reach further back than the account: skip the flat zero tail.
    sorted_dates = sorted(d for d in all_dates if d >= first_date.isoformat())

    holdings: dict[str, Decimal] = {}
    cash = ZERO
    net_deposits = ZERO
    # Base-currency cost of buys (minus proceeds of sells) booked without a cash effect: money that came
    # from outside the portfolio without a deposit row.
    outside_funding = ZERO
    # Most recent trade price per symbol: the valuation fallback for symbols with no price history.
    last_trade_price: dict[str, Decimal] = {}

    timeline = []
    for d in sorted_dates:
        fx.fallback = False
        for t in by_day.get(d, ()):
            if t.symbol == "CASH" and t.type in ("deposit", "withdrawal"):
                signed = t.quantity if t.type == "deposit" else -t.quantity
                cash += signed
                net_deposits += signed
            elif t.type in _CASH_TYPES:
                cash += t.cash_amount or ZERO
            elif t.type == "buy":
                if t.cash_amount is not None:
                    cash += t.cash_amount
                else:
                    outside_funding += fx.to_base(t.quantity * t.price + t.fees, t.currency, d)
                holdings[t.symbol] = holdings.get(t.symbol, ZERO) + t.quantity
                last_trade_price[t.symbol] = t.price
            elif t.type == "sell":
                if t.cash_amount is not None:
                    cash += t.cash_amount
                else:
                    outside_funding -= fx.to_base(t.quantity * t.price - t.fees, t.currency, d)
                holdings[t.symbol] = max(ZERO, holdings.get(t.symbol, ZERO) - t.quantity)
                last_trade_price[t.symbol] = t.price

        total_value = cash
        for sym, qty in holdings.items():
            if qty <= 0:
                continue
            held_series = price_history.get(sym)
            price = held_series.at(d)[0] if held_series else None
            if price is None:
                # No history (unlisted symbol, failed fetch): the last trade price, never 0.
                price = last_trade_price.get(sym, ZERO)
            total_value += fx.to_base(qty * price, symbol_currency.get(sym, "USD"), d)

        invested = net_deposits + outside_funding
        day_trades = [
            {"symbol": t.symbol, "type": t.type, "quantity": t.quantity, "price": t.price}
            for t in by_day.get(d, ())
        ]
        timeline.append(
            {
                "date": d,
                "value": quantize_to(total_value, "0.01"),
                "cost": quantize_to(invested, "0.01"),
                "pnl": quantize_to(total_value - invested, "0.01"),
                "trades": day_trades or None,
                "fx_fallback": fx.fallback,
            }
        )
    return timeline
