"""Cost basis in the base currency, from the trade log (average cost method).

What a holding cost is what it cost in the base currency on the day of each buy: the trade's recorded
cash effect (`cash_amount`, base currency at the booking's rate) or, when the trade moved no cash,
the amount converted at the buy day's exchange rate (stored or feed history, the nearest earlier
day; the current rate when there is none). A sell takes out the average cost of the units sold,
so the basis stays proportional. P/L is then value now minus that basis, which for a foreign holding
splits into a price effect (price change at the rate of the purchase) and a currency effect (rate
change on the value now). The same buys give the money that came from outside the portfolio
(`outside_funding`), the part of "invested" that is not a deposit.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO
from app.models.portfolio import StockPosition, StockTransaction
from app.services.market.currency import normalize_currency
from app.services.market.fx_history import DatedSeries, get_fx_history
from app.services.portfolio.ledger import _order  # same replay order as the positions


@dataclass(frozen=True)
class Basis:
    """The units still held and what they cost, in the base currency."""

    quantity: Decimal
    cost: Decimal


class RateBook:
    """The base-currency rate of a day: history first (loaded once per currency, and only when a
    trade needs it), the current rate when the history has nothing for that day or before."""

    def __init__(self, base: str, current: dict[str, Decimal]) -> None:
        self.base = normalize_currency(base)[0]
        self.current = current
        self._history: dict[str, DatedSeries] = {}
        self._loaded: set[str] = set()
        self.approximate = False

    async def load(self, currency: str) -> None:
        major = normalize_currency(currency)[0]
        if major == self.base or major in self._loaded:
            return
        self._loaded.add(major)
        data = await get_fx_history(major, self.base, "max")
        if data:
            self._history[major] = DatedSeries(data)

    def to_base(self, amount: Decimal, currency: str, day: str) -> Decimal:
        major, divisor = normalize_currency(currency)
        if major == self.base:
            return amount / divisor
        series = self._history.get(major)
        rate = series.at(day)[0] if series else None
        if rate is None:
            rate = self.current.get(major, Decimal(1))
            self.approximate = True
        return amount / divisor * rate


def _needs_rate(trade: StockTransaction) -> bool:
    return trade.cash_amount is None


def _trade_cost(trade: StockTransaction, book: RateBook) -> Decimal:
    """What a buy cost in the base currency."""
    if trade.cash_amount is not None:
        return abs(trade.cash_amount)
    gross = trade.quantity * trade.price + trade.fees
    return book.to_base(gross, trade.currency, trade.executed_at.date().isoformat())


def fold(trades: Iterable[StockTransaction], book: RateBook) -> Basis:
    """Replay buys and sells in the order the positions use; the basis of what is still held."""
    qty, cost = ZERO, ZERO
    for t in sorted((t for t in trades if t.type in ("buy", "sell")), key=_order):
        if t.type == "buy":
            qty += t.quantity
            cost += _trade_cost(t, book)
        elif t.quantity <= qty:
            cost -= cost * t.quantity / qty
            qty -= t.quantity
            if qty <= 0:
                qty, cost = ZERO, ZERO
    return Basis(qty, cost)


def outside_funding(trades: Iterable[StockTransaction], book: RateBook) -> Decimal:
    """Base-currency cost of buys (minus proceeds of sells) booked without a cash effect: money
    that came from, or went to, outside the portfolio without a deposit or withdrawal."""
    total = ZERO
    for t in trades:
        if t.type not in ("buy", "sell") or t.cash_amount is not None:
            continue
        day = t.executed_at.date().isoformat()
        if t.type == "buy":
            total += book.to_base(t.quantity * t.price + t.fees, t.currency, day)
        else:
            total -= book.to_base(t.quantity * t.price - t.fees, t.currency, day)
    return total


async def load_trades(
    db: AsyncSession, user_id: str, symbols: Sequence[str] | None = None
) -> list[StockTransaction]:
    conditions = [StockTransaction.user_id == user_id, StockTransaction.type.in_(("buy", "sell"))]
    if symbols is not None:
        conditions.append(StockTransaction.symbol.in_(symbols))
    return list((await db.execute(select(StockTransaction).where(and_(*conditions)))).scalars().all())


async def _prepare(book: RateBook, trades: Iterable[StockTransaction]) -> None:
    for t in trades:
        if _needs_rate(t):
            await book.load(t.currency)


async def position_bases(
    db: AsyncSession,
    user_id: str,
    positions: Sequence[StockPosition],
    base: str,
    current_rates: dict[str, Decimal],
) -> dict[str, Decimal]:
    """Position id -> cost basis in the base currency, for positions whose trade log replays to the
    quantity held. A position edited by hand (quantity not matching its log) is left out: the caller
    falls back to the average cost price at the current rate."""
    held = [p for p in positions if p.symbol != "CASH"]
    if not held:
        return {}
    by_key: dict[tuple[str, str], list[StockTransaction]] = defaultdict(list)
    for t in await load_trades(db, user_id, sorted({p.symbol for p in held})):
        by_key[(t.account_id, t.symbol)].append(t)
    book = RateBook(base, current_rates)
    out: dict[str, Decimal] = {}
    for p in held:
        trades = by_key.get((p.account_id, p.symbol), [])
        await _prepare(book, trades)
        basis = fold(trades, book)
        if basis.quantity == p.quantity and basis.quantity > 0:
            out[p.id] = basis.cost
    return out


async def user_outside_funding(
    db: AsyncSession, user_id: str, base: str, current_rates: dict[str, Decimal]
) -> Decimal:
    trades = [t for t in await load_trades(db, user_id) if _needs_rate(t)]
    book = RateBook(base, current_rates)
    await _prepare(book, trades)
    return outside_funding(trades, book)
