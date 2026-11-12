"""Positions: the brokerage account, the CASH position, direct edits, net worth."""

from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to, to_decimal
from app.models.account import Account
from app.models.ledger import Transaction
from app.models.portfolio import StockPosition
from app.services import colors
from app.services.market.currency import get_cached_fx_rate, normalize_currency
from app.services.market.quote_store import last_price_major, load_quotes
from app.services.portfolio.errors import PositionNotFoundError
from app.services.user_time import get_base_currency


async def get_or_create_brokerage(db: AsyncSession, user_id: str) -> Account:
    result = await db.execute(
        select(Account)
        .where(and_(Account.user_id == user_id, Account.kind == "broker"))
        .order_by(Account.created_at, Account.id)
        .limit(1)
    )
    account = result.scalar_one_or_none()
    if not account:
        account = Account(user_id=user_id, name="Portfolio", kind="broker", currency="USD")
        db.add(account)
        await db.flush()
    return account


async def get_cash_position(db: AsyncSession, user_id: str, account_id: str) -> StockPosition:
    """Get or create the account's CASH position (one per account)."""
    result = await db.execute(
        select(StockPosition)
        .where(
            and_(
                StockPosition.user_id == user_id,
                StockPosition.account_id == account_id,
                StockPosition.symbol == "CASH",
            )
        )
        .limit(1)
    )
    cash = result.scalar_one_or_none()
    if not cash:
        cash = StockPosition(
            user_id=user_id,
            account_id=account_id,
            symbol="CASH",
            name="Cash (Uninvested)",
            asset_type="cash",
            quantity=ZERO,
            avg_cost_price=Decimal(1),
            currency=await get_base_currency(db, user_id),
        )
        db.add(cash)
        await db.flush()
    return cash


async def compute_total_wealth(db: AsyncSession, user_id: str) -> Decimal:
    """Real net worth: stock/ETF/crypto position value (at last known price,
    not live-refreshed here) + the CASH position + every bank account's
    transaction-derived balance.

    Shared by the agent's /goals/progress and the dashboard's savings-goal
    endpoints so progress is computed from actual wealth instead of the
    manual, never-updated SavingsGoal.current_amount column.
    """
    pos_result = await db.execute(select(StockPosition).where(StockPosition.user_id == user_id))
    positions = pos_result.scalars().all()
    # Position prices are native-currency: convert to the base currency with the cached FX
    # rate. A never-fetched pair falls back to 1 (same graceful degradation
    # as the trade-history display totals; get_portfolio remains the source
    # of warned, live-priced valuations).
    base = await get_base_currency(db, user_id)
    portfolio_value = ZERO
    stored = await load_quotes(db, {p.symbol for p in positions if p.symbol != "CASH"})
    for p in positions:
        if p.symbol == "CASH":
            continue
        ccy = p.currency or base
        _, divisor = normalize_currency(ccy)
        fx = get_cached_fx_rate(ccy, base) or Decimal(1)
        portfolio_value += (
            (last_price_major(stored.get(p.symbol)) or p.avg_cost_price) * p.quantity / divisor * fx
        )
    cash_in_portfolio = sum((p.quantity for p in positions if p.symbol == "CASH"), ZERO)  # every account

    acct_result = await db.execute(
        select(Account).where(and_(Account.user_id == user_id, Account.kind == "bank"))
    )
    bank_balance = ZERO
    for acct in acct_result.scalars().all():
        bal_result = await db.execute(
            select(func.coalesce(func.sum(Transaction.amount), 0)).where(
                and_(
                    Transaction.user_id == user_id,
                    Transaction.account_id == acct.id,
                )
            )
        )
        bank_balance += to_decimal(bal_result.scalar())

    return portfolio_value + cash_in_portfolio + bank_balance


async def update_position(db: AsyncSession, user_id: str, position_id: str, updates: dict[str, Any]) -> None:
    result = await db.execute(
        select(StockPosition).where(
            and_(
                StockPosition.id == position_id,
                StockPosition.user_id == user_id,
            )
        )
    )
    pos = result.scalar_one_or_none()
    if not pos:
        raise PositionNotFoundError(position_id)
    if updates.get("quantity") is not None:
        pos.quantity = quantize_to(to_decimal(updates["quantity"]), "0.00000001")
    if updates.get("avg_cost_price") is not None:
        pos.avg_cost_price = quantize_to(to_decimal(updates["avg_cost_price"]), "0.000001")
    if updates.get("color_index") is not None:
        await colors.set_holding_color(db, user_id, pos.symbol, updates["color_index"])
    await db.commit()


async def delete_position(db: AsyncSession, user_id: str, position_id: str) -> None:
    result = await db.execute(
        select(StockPosition).where(
            and_(
                StockPosition.id == position_id,
                StockPosition.user_id == user_id,
            )
        )
    )
    pos = result.scalar_one_or_none()
    if not pos:
        raise PositionNotFoundError(position_id)
    await db.delete(pos)
    await db.commit()
