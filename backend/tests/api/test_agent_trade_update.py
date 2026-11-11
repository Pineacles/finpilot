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


async def test_delete_trade_that_a_later_sell_depends_on_is_409(db, agent_client):
    from datetime import UTC, datetime

    client = await agent_client("write")
    acct = Account(user_id=client.user.id, name="Portfolio", kind="broker", currency="CHF")
    db.add(acct)
    await db.flush()
    rows = [
        StockTransaction(
            user_id=client.user.id, account_id=acct.id, symbol="ACME", type=kind, quantity=qty, price=10,
            currency="CHF", executed_at=datetime(2026, 3, day, tzinfo=UTC),
        )
        for kind, qty, day in (("buy", 5, 1), ("sell", 3, 2))
    ]  # fmt: skip
    db.add_all(rows)
    await db.flush()
    resp = await client.delete(f"/api/agent/trades/{rows[0].id}")
    assert resp.status_code == 409
    assert "ACME" in resp.json()["detail"]
    assert (await client.delete(f"/api/agent/trades/{rows[1].id}")).status_code == 200
    assert (await client.delete(f"/api/agent/trades/{rows[0].id}")).status_code == 200


async def test_patch_that_makes_a_position_negative_is_422(db, agent_client):
    from datetime import UTC, datetime

    client = await agent_client("write")
    acct = Account(user_id=client.user.id, name="Portfolio", kind="broker", currency="CHF")
    db.add(acct)
    await db.flush()
    buy = StockTransaction(
        user_id=client.user.id, account_id=acct.id, symbol="ACME", type="buy", quantity=5, price=10,
        currency="CHF", executed_at=datetime(2026, 3, 1, tzinfo=UTC),
    )  # fmt: skip
    sell = StockTransaction(
        user_id=client.user.id, account_id=acct.id, symbol="ACME", type="sell", quantity=3, price=10,
        currency="CHF", executed_at=datetime(2026, 3, 2, tzinfo=UTC),
    )  # fmt: skip
    db.add_all([buy, sell])
    await db.flush()
    resp = await client.patch(f"/api/agent/trades/{buy.id}", json={"quantity": "2"})
    assert resp.status_code == 422
    assert "negative" in resp.json()["detail"]
