"""Trades: buy, sell, cash deposit/withdraw, history and edits."""

import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.money import ZERO, normalize_iso_currency, quantize_to, to_decimal
from app.models.portfolio import StockPosition, StockTransaction
from app.services import colors
from app.services.market import classification
from app.services.market.currency import get_fx_rate
from app.services.market.prices import get_quote
from app.services.market.quote_store import store_quote
from app.services.portfolio.errors import (
    FxRateUnavailableError,
    InsufficientCashError,
    InsufficientSharesError,
    InvalidTickerError,
)
from app.services.portfolio.positions import get_cash_position, get_or_create_brokerage
from app.services.portfolio.trade_currency import resolve_trade_currency
from app.services.portfolio.trade_log import STORED_TRADE_TYPE
from app.services.user_time import get_base_currency

logger = logging.getLogger(__name__)


async def _cash_move(
    db: AsyncSession,
    user_id: str,
    account_id: str,
    *,
    trade_type: str,
    qty: Decimal,
    currency: str,
    base: str,
    executed_at: datetime,
) -> dict[str, Any]:
    """Cash deposit or withdraw (the CASH position is base-currency denominated)."""
    currency = normalize_iso_currency(currency)
    amount = quantize_to(qty, "0.01")
    cash = await get_cash_position(db, user_id, account_id)
    if trade_type == "deposit":
        cash.quantity += amount
    else:
        if cash.quantity < amount:
            raise InsufficientCashError(cash.quantity, currency=base)
        cash.quantity -= amount

    db.add(
        StockTransaction(
            user_id=user_id,
            account_id=account_id,
            symbol="CASH",
            type=STORED_TRADE_TYPE.get(trade_type, trade_type),
            quantity=qty,
            price=Decimal(1),
            fees=ZERO,
            currency=currency,
            executed_at=executed_at,
            cash_amount=amount if trade_type == "deposit" else -amount,
        )
    )
    await db.commit()
    return {"status": "ok", "cash_balance": cash.quantity}


async def _apply_buy(
    db: AsyncSession,
    user_id: str,
    account_id: str,
    position: StockPosition | None,
    *,
    ticker: str,
    quote: dict[str, Any],
    qty: Decimal,
    trade_price: Decimal,
    trade_ccy: str,
    total_cost_base: Decimal,
    base: str,
    deduct_from_cash: bool,
) -> None:
    # Cash is in the base currency, so the trade amount is converted first.
    if deduct_from_cash:
        cash = await get_cash_position(db, user_id, account_id)
        if cash.quantity < total_cost_base:
            raise InsufficientCashError(cash.quantity, total_cost_base, base)
        cash.quantity = quantize_to(cash.quantity - total_cost_base, "0.00000001")

    if position:
        # Update avg cost: weighted average
        old_total = position.avg_cost_price * position.quantity
        new_total = trade_price * qty
        new_qty = position.quantity + qty
        position.avg_cost_price = (
            quantize_to((old_total + new_total) / new_qty, "0.000001") if new_qty else ZERO
        )
        position.quantity = new_qty
    else:
        db.add(
            StockPosition(
                user_id=user_id,
                account_id=account_id,
                symbol=ticker,
                name=quote.get("name", ticker),
                quantity=qty,
                avg_cost_price=quantize_to(trade_price, "0.000001"),
                currency=trade_ccy,
            )
        )
        await store_quote(db, ticker, quote)
        await colors.ensure_holding_colors(db, user_id, [ticker])


async def _apply_sell(
    db: AsyncSession,
    user_id: str,
    account_id: str,
    position: StockPosition | None,
    *,
    qty: Decimal,
    proceeds_base: Decimal,
    deduct_from_cash: bool,
) -> None:
    if not position or position.quantity < qty:
        raise InsufficientSharesError(position.quantity if position else ZERO)

    # Proceeds go to cash in the base currency (converted from the trade currency)
    if deduct_from_cash:
        cash = await get_cash_position(db, user_id, account_id)
        cash.quantity = quantize_to(cash.quantity + proceeds_base, "0.00000001")

    position.quantity -= qty
    if position.quantity <= 0:
        await db.delete(position)


async def execute_trade(
    db: AsyncSession,
    user_id: str,
    *,
    symbol: str,
    type: str = "buy",
    quantity: Decimal | int | str,
    price: Decimal | int | str = 0,
    currency: str = "USD",
    trade_date: str | None = None,
    fees: Decimal | int | str = 0,
    deduct_from_cash: bool = True,
    confirm_currency: bool = False,
) -> dict[str, Any]:
    """Record a trade. Supports buy, sell, deposit (cash), withdraw (cash)."""
    account = await get_or_create_brokerage(db, user_id)
    ticker = symbol.upper().strip()
    trade_type = type.lower()
    executed_at = datetime.fromisoformat(trade_date).replace(tzinfo=UTC) if trade_date else utcnow()
    qty = quantize_to(to_decimal(quantity), "0.00000001")
    price_in = to_decimal(price)
    fees_in = to_decimal(fees)
    base = await get_base_currency(db, user_id)

    if trade_type not in ("buy", "sell", "deposit", "withdraw"):
        raise ValueError("Type must be buy, sell, deposit, or withdraw")

    if trade_type in ("deposit", "withdraw"):
        return await _cash_move(
            db,
            user_id,
            account.id,
            trade_type=trade_type,
            qty=qty,
            currency=currency,
            base=base,
            executed_at=executed_at,
        )

    if ticker == "CASH":
        raise ValueError("Use deposit/withdraw for cash")

    quote = await get_quote(ticker)
    if not quote:
        raise InvalidTickerError(ticker)

    trade_price = price_in or to_decimal(quote["price"])
    trade_ccy, trade_price, fees_major = resolve_trade_currency(
        ticker, quote, currency, price_in, trade_price, fees_in, confirm_currency
    )
    total_cost = trade_price * qty + fees_major

    if trade_ccy != base:
        maybe_fx = await get_fx_rate(trade_ccy, base)
        if maybe_fx is None:
            raise FxRateUnavailableError(trade_ccy, base)
        fx = to_decimal(maybe_fx)
    else:
        fx = Decimal(1)
    total_cost_base = quantize_to(total_cost * fx, "0.01")
    proceeds_base = quantize_to(((trade_price * qty) - fees_major) * fx, "0.01")

    result = await db.execute(
        select(StockPosition).where(
            and_(
                StockPosition.user_id == user_id,
                StockPosition.account_id == account.id,
                StockPosition.symbol == ticker,
            )
        )
    )
    position = result.scalar_one_or_none()
    is_new_position = trade_type == "buy" and position is None

    if trade_type == "buy":
        await _apply_buy(
            db,
            user_id,
            account.id,
            position,
            ticker=ticker,
            quote=quote,
            qty=qty,
            trade_price=trade_price,
            trade_ccy=trade_ccy,
            total_cost_base=total_cost_base,
            base=base,
            deduct_from_cash=deduct_from_cash,
        )
    else:
        await _apply_sell(
            db,
            user_id,
            account.id,
            position,
            qty=qty,
            proceeds_base=proceeds_base,
            deduct_from_cash=deduct_from_cash,
        )

    # Log trade (use corrected trade_ccy, not the raw user-supplied currency)
    cash_amount = (-total_cost_base if trade_type == "buy" else proceeds_base) if deduct_from_cash else None
    db.add(
        StockTransaction(
            user_id=user_id,
            account_id=account.id,
            symbol=ticker,
            type=trade_type,
            quantity=qty,
            price=quantize_to(trade_price, "0.000001"),
            fees=quantize_to(fees_major, "0.01"),
            currency=trade_ccy,
            executed_at=executed_at,
            cash_amount=cash_amount,
        )
    )
    await db.commit()

    if is_new_position:
        # Best-effort: a new position created through a trade should get an
        # asset-type classification, but a classification failure (e.g. the
        # Yahoo lookup being down) must never fail the trade itself.
        try:
            await classification.ensure_classified(db, user_id, ticker)
        except Exception as e:
            logger.warning("ensure_classified failed for new position %s: %s", ticker, e)

    return {
        "status": "ok",
        "symbol": ticker,
        "type": trade_type,
        "quantity": qty,
        "price": quantize_to(trade_price, "0.000001"),
        "currency": trade_ccy,
    }
