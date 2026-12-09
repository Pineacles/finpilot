"""Spending per merchant, and the count behind "use this category for my other payments"."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.models.categorization import Category
from app.models.ledger import Transaction
from app.services import merchant_stats
from tests.ingest.helpers import make_account

TODAY = dt.date(2026, 11, 12)


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    async def fake(db, user_id):
        return TODAY

    monkeypatch.setattr(merchant_stats, "user_today", fake)


async def _txn(db, uid, account, day, amount, merchant, **kw):
    row = Transaction(
        user_id=uid,
        account_id=account.id,
        status=kw.pop("status", "booked"),
        kind=kw.pop("kind", "regular"),
        date=day,
        amount=Decimal(amount),
        currency="CHF",
        merchant=merchant,
        source="manual",
        **kw,
    )
    db.add(row)
    await db.flush()
    return row


async def test_merchants_total_count_average_share_and_months(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    pay = Category(user_id=uid, name="Pay", type="income", color_index=1)
    db.add(pay)
    await db.flush()
    await _txn(db, uid, bank, dt.date(2026, 9, 5), "-30", "Corner Shop")
    await _txn(db, uid, bank, dt.date(2026, 11, 2), "-50", "Corner Shop")
    await _txn(db, uid, bank, dt.date(2026, 10, 3), "-20", "Bakery")
    await _txn(db, uid, bank, dt.date(2026, 10, 4), "-100", "Corner Shop", status="void")
    await _txn(db, uid, bank, dt.date(2026, 10, 5), "-300", "Move", kind="transfer")
    await _txn(db, uid, bank, dt.date(2026, 10, 6), "-15", "Employer", category_id=pay.id)
    await _txn(db, uid, bank, dt.date(2026, 10, 7), "3000", "Employer")
    await _txn(db, uid, bank, dt.date(2026, 8, 30), "-999", "Corner Shop")  # before the window
    body = (await auth_client.get("/api/dashboard/stats/merchants", params={"months": 3})).json()
    assert body["month_labels"] == ["2026-09", "2026-10", "2026-11"]
    assert Decimal(str(body["total"])) == 100 and body["merchant_count"] == 2
    shop, bakery = body["merchants"]
    assert shop["merchant"] == "Corner Shop" and Decimal(str(shop["total"])) == 80
    assert shop["payments"] == 2 and Decimal(str(shop["average"])) == 40
    assert Decimal(str(shop["share"])) == 80
    assert [Decimal(str(v)) for v in shop["series"]] == [30, 0, 50]
    assert bakery["merchant"] == "Bakery" and [Decimal(str(v)) for v in bakery["series"]] == [0, 20, 0]


async def test_merchants_limit_validation_and_other_users(db, auth_client, user):
    other = await user()
    bank = await make_account(db, other.id)
    await _txn(db, other.id, bank, dt.date(2026, 10, 3), "-500", "Secret")
    empty = (await auth_client.get("/api/dashboard/stats/merchants")).json()
    assert empty["merchants"] == [] and empty["merchant_count"] == 0
    mine = await make_account(db, auth_client.user.id, name="Mine")
    for i, name in enumerate(["A", "B", "C"]):
        await _txn(db, auth_client.user.id, mine, dt.date(2026, 10, 3), f"-{10 + i}", name)
    body = (await auth_client.get("/api/dashboard/stats/merchants", params={"limit": 2})).json()
    assert [m["merchant"] for m in body["merchants"]] == ["C", "B"] and body["merchant_count"] == 3
    for bad in ({"months": 0}, {"months": 61}, {"limit": 0}):
        assert (await auth_client.get("/api/dashboard/stats/merchants", params=bad)).status_code == 422


async def test_similar_count_skips_void_and_split_and_foreign(db, auth_client, user):
    from app.models.ledger import TransactionSplit

    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    cat = Category(user_id=uid, name="Food", type="expense", color_index=1)
    db.add(cat)
    await db.flush()
    first = await _txn(db, uid, bank, dt.date(2026, 10, 1), "-10", "Deli")
    await _txn(db, uid, bank, dt.date(2026, 10, 2), "-10", "Deli")
    await _txn(db, uid, bank, dt.date(2026, 10, 3), "-10", "Deli")
    await _txn(db, uid, bank, dt.date(2026, 10, 4), "-10", "Deli", status="void")
    await _txn(db, uid, bank, dt.date(2026, 10, 5), "-10", "Other")
    split = await _txn(db, uid, bank, dt.date(2026, 10, 6), "-10", "Deli")
    db.add(TransactionSplit(user_id=uid, transaction_id=split.id, category_id=cat.id, amount=Decimal("-10")))
    await db.flush()
    res = await auth_client.get(f"/api/dashboard/transactions/{first.id}/similar-count")
    assert res.status_code == 200 and res.json() == {"count": 2}
    stranger = await user()
    theirs = await make_account(db, stranger.id)
    foreign = await _txn(db, stranger.id, theirs, dt.date(2026, 10, 1), "-10", "Deli")
    assert (
        await auth_client.get(f"/api/dashboard/transactions/{foreign.id}/similar-count")
    ).status_code == 404


async def test_bulk_categorize_ends_a_split_like_a_single_edit(db, auth_client):
    from sqlalchemy import select

    from app.models.ledger import TransactionSplit

    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    a = Category(user_id=uid, name="A", type="expense", color_index=1)
    b = Category(user_id=uid, name="B", type="expense", color_index=2)
    db.add_all([a, b])
    await db.flush()
    split = await _txn(db, uid, bank, dt.date(2026, 10, 6), "-10", "Deli")
    plain = await _txn(db, uid, bank, dt.date(2026, 10, 7), "-5", "Deli")
    db.add(TransactionSplit(user_id=uid, transaction_id=split.id, category_id=a.id, amount=Decimal("-10")))
    await db.flush()
    res = await auth_client.post(
        "/api/dashboard/categorize/bulk-manual",
        json={"transaction_ids": [split.id, plain.id], "category_id": b.id},
    )
    assert res.status_code == 200 and res.json()["updated"] == 2
    left = (
        await db.execute(select(TransactionSplit).where(TransactionSplit.transaction_id == split.id))
    ).all()
    assert left == []
