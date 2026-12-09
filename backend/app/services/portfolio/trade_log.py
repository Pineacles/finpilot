"""Trade log: history, FX for display totals, edit and delete."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import normalize_iso_currency, quantize_to, to_decimal
from app.models.portfolio import StockTransaction
from app.services.market.currency import get_cached_fx_rate, get_fx_rate
from app.services.portfolio import ledger
from app.services.portfolio.errors import TradeNotFoundError

# The API says "withdraw"; the stored trade type is "withdrawal".
STORED_TRADE_TYPE = {"withdraw": "withdrawal"}
_STORED_TRADE_TYPES = {"buy", "sell", "dividend", "fee", "deposit", "withdrawal", "interest"}
# A type edit stays inside its family: the cash effect is derived differently for each.
_FAMILIES = ({"buy", "sell"}, {"deposit", "withdrawal"}, {"dividend", "fee", "interest"})
_CHANGES_CASH = ("quantity", "price", "fees", "type", "currency")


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


_CASH_ONLY = {"dividend", "fee", "interest"}


def trade_totals(t: StockTransaction, fx: dict[str, Decimal]) -> tuple[Decimal, Decimal]:
    """`(total, total in the base currency)` of a row. A buy or sell is units x price. A dividend,
    fee or interest row has no units: its total is the cash it moved, which is booked in the base
    currency (`cash_amount`), so both figures are that amount."""
    if t.type in _CASH_ONLY and t.quantity == 0 and t.cash_amount is not None:
        cash = quantize_to(t.cash_amount, "0.01")
        return cash, cash
    gross = t.quantity * t.price
    return gross, quantize_to(gross * fx.get(t.currency, Decimal(1)), "0.01")


def trade_view(t: StockTransaction, fx: dict[str, Decimal]) -> dict[str, Any]:
    """A trade as the API lists it, with its totals converted at `fx` (currency -> base rate; a
    currency missing from it shows 1x)."""
    one = Decimal(1)
    total, total_base = trade_totals(t, fx)
    return {
        "id": t.id,
        "symbol": t.symbol,
        "type": t.type,
        "quantity": t.quantity,
        "price": t.price,
        "fees": t.fees,
        "currency": t.currency,
        "date": t.executed_at.isoformat(),
        "total": total,
        "total_chf": total_base,
        "fees_chf": quantize_to(t.fees * fx.get(t.currency, one), "0.01"),
    }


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


def _gross(kind: str, quantity: Decimal, price: Decimal, fees: Decimal) -> Decimal:
    qty, px, fee = to_decimal(quantity), to_decimal(price), to_decimal(fees)
    return qty * px + fee if kind == "buy" else qty * px - fee


def _rescaled_cash_amount(txn: StockTransaction, before: dict[str, Any]) -> Decimal | None:
    """The cash effect after an edit, keeping the exchange rate the trade was booked at."""
    if txn.type in ("deposit", "withdrawal"):
        amount = quantize_to(to_decimal(txn.quantity), "0.01")
        return amount if txn.type == "deposit" else -amount
    if before["cash_amount"] is None:
        return None  # booked without touching cash: stays that way
    old_gross = _gross(before["type"], before["quantity"], before["price"], before["fees"])
    if old_gross <= 0:
        kept: Decimal = before["cash_amount"]  # nothing to scale by; keep what was booked
        return kept
    rate = abs(before["cash_amount"]) / old_gross
    new_gross = _gross(txn.type, txn.quantity, txn.price, txn.fees)
    amount = quantize_to(new_gross * rate, "0.01")
    return -amount if txn.type == "buy" else amount


def _apply_updates(txn: StockTransaction, updates: dict[str, Any]) -> None:
    if updates.get("symbol") is not None:
        txn.symbol = updates["symbol"].upper().strip()
    if updates.get("type") is not None:
        stored_type = STORED_TRADE_TYPE.get(updates["type"], updates["type"])
        if stored_type not in _STORED_TRADE_TYPES:
            raise ValueError(f"Invalid trade type: {updates['type']}")
        if not any(txn.type in fam and stored_type in fam for fam in _FAMILIES):
            raise ValueError(f"A {txn.type} cannot be changed into a {stored_type}: delete and re-enter it")
        txn.type = stored_type
    if updates.get("quantity") is not None:
        txn.quantity = quantize_to(to_decimal(updates["quantity"]), "0.00000001")
    if updates.get("price") is not None:
        txn.price = quantize_to(to_decimal(updates["price"]), "0.000001")
    if updates.get("fees") is not None:
        txn.fees = quantize_to(to_decimal(updates["fees"]), "0.01")
    if updates.get("currency") is not None:
        txn.currency = normalize_iso_currency(updates["currency"])
    if updates.get("date") is not None:
        txn.executed_at = datetime.fromisoformat(updates["date"]).replace(tzinfo=UTC)


async def _recompute(db: AsyncSession, txn: StockTransaction, symbols: set[str]) -> None:
    await db.flush()
    await ledger.recompute_positions(db, txn.user_id, txn.account_id, symbols)
    await ledger.recompute_cash(db, txn.user_id, txn.account_id)


async def update_trade(
    db: AsyncSession, user_id: str, trade_id: str, updates: dict[str, Any]
) -> StockTransaction:
    """Update a stock transaction, then recompute the affected position(s) and the account's
    cash from the trade log. `updates` keys: symbol, type, quantity, price, fees, currency,
    date. Only non-None values are applied. An edit that would sell shares that were never
    held (at any point in time) raises NegativePositionError and changes nothing."""
    txn = await _get_owned_trade(db, user_id, trade_id)
    before = {k: getattr(txn, k) for k in ("type", "quantity", "price", "fees", "currency", "cash_amount")}
    symbols = {txn.symbol}
    async with db.begin_nested():
        _apply_updates(txn, updates)
        if txn.currency != before["currency"] and before["cash_amount"] is not None and txn.symbol != "CASH":
            raise ValueError("Changing a trade's currency is not supported: delete and re-enter it")
        if txn.type in ("dividend", "fee", "interest") and any(
            before[k] != getattr(txn, k) for k in _CHANGES_CASH
        ):
            raise ValueError(f"Edit a {txn.type} by deleting and re-entering it")
        txn.cash_amount = (
            before["cash_amount"]
            if txn.type in ("dividend", "fee", "interest")
            else _rescaled_cash_amount(txn, before)
        )
        symbols.add(txn.symbol)
        await _recompute(db, txn, symbols)
    await db.commit()
    return txn


async def delete_trade(db: AsyncSession, user_id: str, trade_id: str) -> None:
    """Delete a stock transaction and recompute the position and cash from what is left.
    Refused (NegativePositionError, nothing deleted) when a later sell depended on it."""
    txn = await _get_owned_trade(db, user_id, trade_id)
    async with db.begin_nested():
        await db.delete(txn)
        await _recompute(db, txn, {txn.symbol})
    await db.commit()
