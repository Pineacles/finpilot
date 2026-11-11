"""Trade edits and deletes recompute positions and cash from the trade log; cash is per account."""

from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.models.account import Account
from app.models.portfolio import StockPosition
from app.services.market import classification
from app.services.portfolio import positions, trade_log, trades
from app.services.portfolio.errors import TradeNotFoundError

CCY = "CHF"  # the default base currency: no FX involved


@contextmanager
def _market(price: str = "100"):
    quote = {"price": Decimal(price), "currency": CCY, "name": "Acme"}
    with (
        patch("app.services.portfolio.trades.get_quote", return_value=quote),
        patch("app.services.portfolio.trades.get_fx_rate", return_value=Decimal(1)),
        patch.object(classification, "ensure_classified", side_effect=Exception("offline")),
    ):
        yield


async def _trade(db, user_id, kind, qty, price="100", day=1, symbol="ACME", fees="0"):
    with _market():
        return await trades.execute_trade(
            db,
            user_id,
            symbol=symbol,
            type=kind,
            quantity=qty,
            price=price,
            currency=CCY,
            fees=fees,
            trade_date=f"2026-03-{day:02d}",
        )


async def _state(db, user_id):
    pos = (await db.execute(select(StockPosition).where(StockPosition.user_id == user_id))).scalars().all()
    for p in pos:
        await db.refresh(p)
    return {p.symbol: (p.quantity, p.avg_cost_price) for p in pos}


async def _txn(db, user_id, kind, symbol="ACME"):
    rows = await trade_log.list_stock_transactions(db, user_id, symbol=symbol, limit=50)
    return next(t for t in rows if t.type == kind)


async def test_update_trade_quantity_adjusts_position_and_cash(db, user_id):
    await _trade(db, user_id, "deposit", 10000, symbol="CASH", price=0)
    await _trade(db, user_id, "buy", 10, "100", day=2)
    buy = await _txn(db, user_id, "buy")

    await trade_log.update_trade(db, user_id, buy.id, {"quantity": "4"})

    state = await _state(db, user_id)
    assert state["ACME"] == (Decimal("4"), Decimal("100"))
    assert state["CASH"][0] == Decimal("9600")


async def test_update_trade_price_changes_average_cost_and_cash(db, user_id):
    await _trade(db, user_id, "deposit", 10000, symbol="CASH", price=0)
    await _trade(db, user_id, "buy", 10, "100", day=2)
    await _trade(db, user_id, "buy", 10, "120", day=3)
    second = next(t for t in await trade_log.list_stock_transactions(db, user_id) if t.price == 120)

    await trade_log.update_trade(db, user_id, second.id, {"price": "140"})

    state = await _state(db, user_id)
    assert state["ACME"] == (Decimal("20"), Decimal("120"))
    assert state["CASH"][0] == Decimal("10000") - 1000 - 1400


async def test_delete_trade_restores_cash_and_removes_the_position(db, user_id):
    await _trade(db, user_id, "deposit", 5000, symbol="CASH", price=0)
    await _trade(db, user_id, "buy", 10, "100", day=2)
    buy = await _txn(db, user_id, "buy")

    await trade_log.delete_trade(db, user_id, buy.id)

    state = await _state(db, user_id)
    assert "ACME" not in state
    assert state["CASH"][0] == Decimal("5000")


async def test_delete_buy_that_a_later_sell_depends_on_is_refused(db, user_id):
    await _trade(db, user_id, "deposit", 5000, symbol="CASH", price=0)
    await _trade(db, user_id, "buy", 10, "100", day=2)
    await _trade(db, user_id, "sell", 6, "110", day=5)
    buy = await _txn(db, user_id, "buy")
    before = await _state(db, user_id)

    with pytest.raises(ValueError, match="ACME"):
        await trade_log.delete_trade(db, user_id, buy.id)

    assert await _state(db, user_id) == before
    assert (await _txn(db, user_id, "buy")).id == buy.id  # still there


async def test_edit_that_makes_a_past_position_negative_is_refused(db, user_id):
    await _trade(db, user_id, "deposit", 5000, symbol="CASH", price=0)
    await _trade(db, user_id, "buy", 10, "100", day=2)
    await _trade(db, user_id, "sell", 6, "110", day=5)
    buy = await _txn(db, user_id, "buy")
    sell = await _txn(db, user_id, "sell")
    before = await _state(db, user_id)

    with pytest.raises(ValueError, match="negative"):
        await trade_log.update_trade(db, user_id, buy.id, {"quantity": "3"})
    with pytest.raises(ValueError):
        await trade_log.update_trade(db, user_id, sell.id, {"quantity": "11"})
    with pytest.raises(ValueError):  # moving the buy after the sell
        await trade_log.update_trade(db, user_id, buy.id, {"date": "2026-03-09"})

    assert await _state(db, user_id) == before
    await db.refresh(buy)
    assert buy.quantity == Decimal("10")


async def test_update_unknown_trade_still_raises_not_found(db, user_id):
    with pytest.raises(TradeNotFoundError):
        await trade_log.update_trade(db, user_id, "00000000-0000-4000-8000-0000000000aa", {"quantity": "1"})


async def test_replaying_the_log_reproduces_the_incremental_bookkeeping(db, user_id):
    from app.services.portfolio import ledger

    await _trade(db, user_id, "deposit", 20000, symbol="CASH", price=0)
    await _trade(db, user_id, "buy", 10, "100", day=2, fees="5")
    await _trade(db, user_id, "buy", 5, "130", day=3)
    await _trade(db, user_id, "sell", 7, "150", day=4, fees="2")
    await _trade(db, user_id, "withdraw", 300, symbol="CASH", price=0, day=6)
    before = await _state(db, user_id)

    account = await positions.get_or_create_brokerage(db, user_id)
    await ledger.recompute_positions(db, user_id, account.id, {"ACME"})
    await ledger.recompute_cash(db, user_id, account.id)

    assert await _state(db, user_id) == before


async def test_cash_position_is_looked_up_per_account(db, user_id):
    a = Account(user_id=user_id, name="Broker A", kind="broker", currency=CCY)
    b = Account(user_id=user_id, name="Broker B", kind="broker", currency=CCY)
    db.add_all([a, b])
    await db.flush()
    cash_a = await positions.get_cash_position(db, user_id, a.id)
    cash_b = await positions.get_cash_position(db, user_id, b.id)
    assert cash_a.id != cash_b.id
    assert cash_a.account_id == a.id
    assert cash_b.account_id == b.id
    assert (await positions.get_cash_position(db, user_id, a.id)).id == cash_a.id


async def test_deposit_currency_is_normalized_and_validated(db, user_id):
    with _market():
        await trades.execute_trade(db, user_id, symbol="CASH", type="deposit", quantity=10, currency="chf")
        with pytest.raises(ValueError, match="ISO 4217"):
            await trades.execute_trade(
                db, user_id, symbol="CASH", type="deposit", quantity=10, currency="xyz"
            )
        with pytest.raises(ValueError):
            await trades.execute_trade(
                db, user_id, symbol="CASH", type="deposit", quantity=10, currency="GBp"
            )
    stored = await trade_log.list_stock_transactions(db, user_id)
    assert [t.currency for t in stored] == ["CHF"]


async def test_valuation_sums_cash_of_every_account(db, user_id):
    from app.services.portfolio import valuation

    for name, amount in (("A", "100"), ("B", "250")):
        acct = Account(user_id=user_id, name=name, kind="broker", currency=CCY)
        db.add(acct)
        await db.flush()
        cash = await positions.get_cash_position(db, user_id, acct.id)
        cash.quantity = Decimal(amount)
    await db.commit()
    result = await valuation.get_portfolio(db, user_id)
    assert result["cash_balance"] == Decimal("350")
