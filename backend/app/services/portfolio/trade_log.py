"""Trade log: history, FX for display totals, edit and delete."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import quantize_to, to_decimal
from app.models.portfolio import StockTransaction
from app.services.market.currency import get_cached_fx_rate, get_fx_rate
from app.services.portfolio.errors import TradeNotFoundError

# The API says "withdraw"; the stored trade type is "withdrawal".
STORED_TRADE_TYPE = {"withdraw": "withdrawal"}
_STORED_TRADE_TYPES = {"buy", "sell", "dividend", "fee", "deposit", "withdrawal"}


async def list_stock_transactions(
    db: AsyncSession, user_id: str, *, symbol: str | None = None, limit: int = 50
) -> list[StockTransaction]:
    query = select(StockTransaction).where(StockTransaction.user_id == user_id)
    if symbol:
        query = query.where(StockTransaction.symbol == symbol.upper())
    query = query.order_by(desc(StockTransaction.executed_at)).limit(limit)
    result = await db.execute(query)
    return list(result.scalars().all())


async def get_fx_rates_for_trades(trades: list[StockTransaction], base: str) -> dict[str, Decimal]:
    """Prefetch FX rates (to `base`) for every distinct trade currency.

    Falls back to a stale cached rate if the live lookup fails; a currency
    genuinely missing from the dict (never known) is left out, and callers
    fall back to displaying 1x for that historical row rather than crashing.
    This is a secondary, backwards-looking display total, not the primary
    base-currency totals guarded by get_portfolio()'s warnings contract.
    """
    currencies = {t.currency for t in trades if t.currency != base}
    fx: dict[str, Decimal] = {}
    for ccy in currencies:
        rate = await get_fx_rate(ccy, base)
        if rate is None:
            rate = get_cached_fx_rate(ccy, base)
        if rate is not None:
            fx[ccy] = to_decimal(rate)
    return fx


async def _get_owned_trade(db: AsyncSession, user_id: str, trade_id: str) -> StockTransaction:
    result = await db.execute(
        select(StockTransaction).where(
            and_(StockTransaction.id == trade_id, StockTransaction.user_id == user_id)
        )
    )
    txn = result.scalar_one_or_none()
    if not txn:
        raise TradeNotFoundError(trade_id)
    return txn


async def update_trade(
    db: AsyncSession, user_id: str, trade_id: str, updates: dict[str, Any]
) -> StockTransaction:
    """Update a stock transaction. `updates` keys: symbol, type, quantity,
    price, fees, currency, date. Only non-None values are applied."""
    txn = await _get_owned_trade(db, user_id, trade_id)

    if updates.get("symbol") is not None:
        txn.symbol = updates["symbol"].upper().strip()
    if updates.get("type") is not None:
        stored_type = STORED_TRADE_TYPE.get(updates["type"], updates["type"])
        if stored_type not in _STORED_TRADE_TYPES:
            raise ValueError(f"Invalid trade type: {updates['type']}")
        txn.type = stored_type
    if updates.get("quantity") is not None:
        txn.quantity = quantize_to(to_decimal(updates["quantity"]), "0.00000001")
    if updates.get("price") is not None:
        txn.price = quantize_to(to_decimal(updates["price"]), "0.000001")
    if updates.get("fees") is not None:
        txn.fees = quantize_to(to_decimal(updates["fees"]), "0.01")
    if updates.get("currency") is not None:
        txn.currency = updates["currency"]
    if updates.get("date") is not None:
        txn.executed_at = datetime.fromisoformat(updates["date"]).replace(tzinfo=UTC)

    await db.commit()
    return txn


async def delete_trade(db: AsyncSession, user_id: str, trade_id: str) -> None:
    txn = await _get_owned_trade(db, user_id, trade_id)
    await db.delete(txn)
    await db.commit()
