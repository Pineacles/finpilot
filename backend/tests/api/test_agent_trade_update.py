"""PATCH /api/agent/trades/{id}: trade type validation and the stored value."""

from __future__ import annotations

from datetime import UTC, datetime

from app.models.account import Account
from app.models.portfolio import StockTransaction


async def _trade(db, owner_id: str) -> StockTransaction:
    acct = Account(user_id=owner_id, name="Portfolio", kind="broker", currency="USD")
    db.add(acct)
    await db.flush()
    trade = StockTransaction(
        user_id=owner_id,
        account_id=acct.id,
        symbol="CASH",
        type="deposit",
        quantity=10,
        price=1,
        currency="CHF",
        executed_at=datetime(2026, 3, 1, tzinfo=UTC),
    )
    db.add(trade)
    await db.flush()
    return trade


async def test_invalid_trade_type_is_422(db, agent_client):
    client = await agent_client("write")
    trade = await _trade(db, client.user.id)
    resp = await client.patch(f"/api/agent/trades/{trade.id}", json={"type": "bogus"})
    assert resp.status_code == 422


async def test_withdraw_alias_is_stored_as_withdrawal(db, agent_client):
    client = await agent_client("write")
    trade = await _trade(db, client.user.id)
    resp = await client.patch(f"/api/agent/trades/{trade.id}", json={"type": "withdraw"})
    assert resp.status_code == 200
    assert resp.json()["type"] == "withdrawal"
    await db.refresh(trade)
    assert trade.type == "withdrawal"
