"""The transaction list filtered by a category and, optionally, everything below it."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from app.models.categorization import Category
from app.models.ledger import Transaction
from tests.ingest.helpers import make_account


async def _cat(db, uid, name, parent_id=None):
    row = Category(user_id=uid, name=name, type="expense", parent_id=parent_id, color_index=1)
    db.add(row)
    await db.flush()
    return row


async def _txn(db, uid, account, day, amount, category_id):
    row = Transaction(
        user_id=uid,
        account_id=account.id,
        status="booked",
        kind="regular",
        date=day,
        amount=Decimal(amount),
        currency="CHF",
        merchant="Shop",
        source="manual",
        category_id=category_id,
    )
    db.add(row)
    await db.flush()
    return row


async def _world(db, uid):
    bank = await make_account(db, uid, name="Bank")
    top = await _cat(db, uid, "Home")
    mid = await _cat(db, uid, "Rent", top.id)
    leaf = await _cat(db, uid, "Parking", mid.id)
    other = await _cat(db, uid, "Fun")
    for i in range(5):
        await _txn(db, uid, bank, dt.date(2026, 10, 1 + i), "-10", top.id)
    await _txn(db, uid, bank, dt.date(2026, 10, 10), "-20", mid.id)
    await _txn(db, uid, bank, dt.date(2026, 10, 11), "-30", leaf.id)
    await _txn(db, uid, bank, dt.date(2026, 10, 12), "-40", other.id)
    return top, mid, leaf, other


async def test_own_category_only_by_default(db, auth_client):
    top, *_ = await _world(db, auth_client.user.id)
    rows = (await auth_client.get("/api/dashboard/transactions", params={"category_id": top.id})).json()
    assert len(rows) == 5


async def test_with_children_includes_every_level_and_nothing_else(db, auth_client):
    top, mid, leaf, other = await _world(db, auth_client.user.id)
    rows = (
        await auth_client.get(
            "/api/dashboard/transactions", params={"category_id": top.id, "include_children": "true"}
        )
    ).json()
    assert len(rows) == 7
    assert {r["category_id"] for r in rows} == {top.id, mid.id, leaf.id}
    sub = (
        await auth_client.get(
            "/api/dashboard/transactions", params={"category_id": mid.id, "include_children": "true"}
        )
    ).json()
    assert len(sub) == 2


async def test_paging_walks_the_whole_subtree_without_repeats(db, auth_client):
    top, *_ = await _world(db, auth_client.user.id)
    seen: list[str] = []
    for offset in (0, 3, 6):
        page = (
            await auth_client.get(
                "/api/dashboard/transactions",
                params={"category_id": top.id, "include_children": "true", "limit": 3, "offset": offset},
            )
        ).json()
        assert len(page) <= 3
        seen += [r["id"] for r in page]
    assert len(seen) == 7 and len(set(seen)) == 7


async def test_another_users_category_is_a_404(db, auth_client, user):
    other = await user()
    foreign = await _cat(db, other.id, "Foreign")
    res = await auth_client.get(
        "/api/dashboard/transactions", params={"category_id": foreign.id, "include_children": "true"}
    )
    assert res.status_code == 404
    missing = await auth_client.get(
        "/api/dashboard/transactions",
        params={"category_id": "00000000-0000-4000-8000-0000000000aa", "include_children": "true"},
    )
    assert missing.status_code == 404
