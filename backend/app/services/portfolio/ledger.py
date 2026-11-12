"""Positions and cash derived from the trade log, the single source of truth.

`stock_transactions` holds every buy, sell, deposit and so on; a position is its replay
(weighted-average cost, quantity) and the CASH position is the sum of `cash_amount`. Edits,
deletes and imports change the log and then recompute, so the numbers cannot drift apart.
A replay that would sell shares that were never held refuses with NegativePositionError.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to, to_decimal
from app.models.portfolio import StockPosition, StockTransaction
from app.services import colors
from app.services.portfolio.positions import get_cash_position

_TYPE_RANK = {"buy": 0, "sell": 2}  # same instant: buys before sells, so a same-day round trip works


class NegativePositionError(ValueError):
    """The log would sell more shares than were held. The message is safe to show."""

    def __init__(self, symbol: str, on_date: str, held: Decimal, needed: Decimal) -> None:
        self.symbol = symbol
        super().__init__(
            f"{symbol}: a sell of {needed} on {on_date} would make the position negative "
            f"(only {held} held at that point)"
        )


@dataclass
class Holding:
    quantity: Decimal
    avg_cost: Decimal
    currency: str


def _order(t: StockTransaction) -> tuple[object, int, str, str]:
    return (t.executed_at, _TYPE_RANK.get(t.type, 1), t.external_ref or "", t.id)


def _fold(
    symbol: str, trades: Iterable[StockTransaction], rejected: list[StockTransaction] | None
) -> Holding | None:
    qty, avg, currency = ZERO, ZERO, ""
    for t in sorted((t for t in trades if t.type in ("buy", "sell")), key=_order):
        if t.type == "buy":
            new_qty = qty + t.quantity
            avg = quantize_to((avg * qty + t.price * t.quantity) / new_qty, "0.000001") if new_qty else ZERO
            qty, currency = new_qty, currency or t.currency
            continue
        if t.quantity > qty:
            if rejected is None:
                raise NegativePositionError(symbol, t.executed_at.date().isoformat(), qty, t.quantity)
            rejected.append(t)
            continue
        qty -= t.quantity
        if qty <= 0:  # closed: the next buy starts a fresh position
            qty, avg, currency = ZERO, ZERO, ""
    return Holding(qty, avg, currency) if qty > 0 else None


def replay(symbol: str, trades: Iterable[StockTransaction]) -> Holding | None:
    """Fold buys and sells in time order; None when nothing is held at the end."""
    return _fold(symbol, trades, None)


def unsellable(symbol: str, trades: Iterable[StockTransaction]) -> list[StockTransaction]:
    """The sells that would take the position negative, skipped one by one (imports report them)."""
    rejected: list[StockTransaction] = []
    _fold(symbol, trades, rejected)
    return rejected


async def load_trades(
    db: AsyncSession, user_id: str, account_id: str, symbols: Sequence[str]
) -> dict[str, list[StockTransaction]]:
    rows = (
        (
            await db.execute(
                select(StockTransaction).where(
                    and_(
                        StockTransaction.user_id == user_id,
                        StockTransaction.account_id == account_id,
                        StockTransaction.symbol.in_(symbols),
                        StockTransaction.type.in_(("buy", "sell")),
                    )
                )
            )
        )
        .scalars()
        .all()
    )
    grouped: dict[str, list[StockTransaction]] = {s: [] for s in symbols}
    for row in rows:
        grouped[row.symbol].append(row)
    return grouped


async def recompute_positions(
    db: AsyncSession,
    user_id: str,
    account_id: str,
    symbols: Iterable[str],
    *,
    names: Mapping[str, str] | None = None,
    isins: Mapping[str, str] | None = None,
    source: str = "manual",
) -> None:
    """Rebuild the account's position for each symbol from its trades (flushed, not committed).

    Raises NegativePositionError before changing anything for the symbol that fails.
    """
    wanted = sorted({s for s in symbols if s != "CASH"})
    if not wanted:
        return
    grouped = await load_trades(db, user_id, account_id, wanted)
    holdings = {sym: replay(sym, grouped[sym]) for sym in wanted}  # all or nothing
    existing = {
        p.symbol: p
        for p in (
            await db.execute(
                select(StockPosition).where(
                    and_(
                        StockPosition.user_id == user_id,
                        StockPosition.account_id == account_id,
                        StockPosition.symbol.in_(wanted),
                    )
                )
            )
        )
        .scalars()
        .all()
    }
    created = [sym for sym, holding in holdings.items() if holding is not None and sym not in existing]
    for sym, holding in holdings.items():
        pos = existing.get(sym)
        if holding is None:
            if pos is not None:
                await db.delete(pos)
        elif pos is None:
            db.add(
                StockPosition(
                    user_id=user_id,
                    account_id=account_id,
                    symbol=sym,
                    name=(names or {}).get(sym, sym),
                    isin=(isins or {}).get(sym),
                    quantity=holding.quantity,
                    avg_cost_price=holding.avg_cost,
                    currency=holding.currency,
                    source=source,
                )
            )
        else:
            pos.quantity, pos.avg_cost_price, pos.currency = (
                holding.quantity,
                holding.avg_cost,
                holding.currency,
            )
            if isins and sym in isins and not pos.isin:
                pos.isin = isins[sym]
    await db.flush()
    if created:
        await colors.ensure_holding_colors(db, user_id, created)


async def recompute_cash(db: AsyncSession, user_id: str, account_id: str) -> StockPosition | None:
    """The account's CASH position equals the sum of the cash effects in its log.

    A cash deposit or withdrawal row without an explicit `cash_amount` counts by its quantity.
    """
    is_cash = StockTransaction.symbol == "CASH"
    fallback = case(
        (and_(is_cash, StockTransaction.type == "deposit"), StockTransaction.quantity),
        (and_(is_cash, StockTransaction.type == "withdrawal"), -StockTransaction.quantity),
        else_=0,
    )
    raw_total = (
        await db.execute(
            select(func.coalesce(func.sum(func.coalesce(StockTransaction.cash_amount, fallback)), 0)).where(
                and_(StockTransaction.user_id == user_id, StockTransaction.account_id == account_id)
            )
        )
    ).scalar_one()
    total = to_decimal(raw_total)
    existing = (
        await db.execute(
            select(StockPosition.id).where(
                and_(
                    StockPosition.user_id == user_id,
                    StockPosition.account_id == account_id,
                    StockPosition.symbol == "CASH",
                )
            )
        )
    ).first()
    if existing is None and not total:
        return None
    cash = await get_cash_position(db, user_id, account_id)
    cash.quantity = quantize_to(total, "0.00000001")
    await db.flush()
    return cash
