"""An agent creates a category and takes it back. Synthetic data only."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import func, select

from app.models.audit import AuditLog
from app.models.categorization import CategorizationRule, Category
from app.models.enums import RuleAuthor
from app.models.planning import Budget
from tests.api.agent import helpers

URL = "/api/agent/categories"
UNDO = "/api/agent/undo"


async def named(db, uid, name) -> list[Category]:
    db.expire_all()
    rows = await db.execute(select(Category).where(Category.user_id == uid, Category.name == name))
    return list(rows.scalars())


async def test_create_returns_the_category_with_defaults_and_an_audit_row(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    res = await client.post(URL, json={"name": "  Gifts  ", "icon": "gift"})
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["name"] == "Gifts" and body["type"] == "expense" and body["icon"] == "gift"
    assert body["parent_id"] is None and body["color_index"] in range(6)
    assert body["undo_token"].startswith("undo_")
    row = (await named(db, uid, "Gifts"))[0]
    assert row.id == body["id"] and row.user_id == uid
    listed = await client.get(URL)
    assert [c for c in listed.json()["items"] if c["id"] == body["id"]]
    audit_rows = (
        (await db.execute(select(AuditLog).where(AuditLog.action == "category.create"))).scalars().all()
    )
    assert len(audit_rows) == 1 and audit_rows[0].entity_id == row.id


async def test_income_type_and_a_parent_of_the_same_type(db, agent_client):
    client = await agent_client("write")
    parent = await helpers.category(db, client.user.id, "Salary", "income")
    res = await client.post(URL, json={"name": "Bonus", "type": "income", "parent_id": parent.id})
    assert res.status_code == 201, res.text
    assert res.json()["type"] == "income" and res.json()["parent_id"] == parent.id


async def test_duplicate_name_is_refused_with_the_existing_id(db, agent_client):
    client = await agent_client("write")
    existing = await helpers.category(db, client.user.id, "Friends")
    res = await client.post(URL, json={"name": "fRiends", "type": "income"})
    assert res.status_code == 409
    assert existing.id in res.json()["detail"] and "Friends" in res.json()["detail"]
    assert len(await named(db, client.user.id, "fRiends")) == 0


async def test_another_users_category_does_not_count_as_a_duplicate(db, agent_client):
    other = await agent_client("write")
    await helpers.category(db, other.user.id, "Friends")
    client = await agent_client("write")
    assert (await client.post(URL, json={"name": "Friends"})).status_code == 201


async def test_wrong_parent_is_refused(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    expense = await helpers.category(db, uid, "Home")
    other = await agent_client("write")
    foreign = await helpers.category(db, other.user.id, "Foreign")
    mismatch = await client.post(URL, json={"name": "Bonus", "type": "income", "parent_id": expense.id})
    assert mismatch.status_code == 422 and "same type" in mismatch.json()["detail"]
    assert (await client.post(URL, json={"name": "Sub", "parent_id": foreign.id})).status_code == 404
    assert (await client.post(URL, json={"name": "Sub", "parent_id": "nope"})).status_code == 404
    assert await named(db, uid, "Bonus") == [] and await named(db, uid, "Sub") == []


async def test_bad_bodies_are_refused(agent_client):
    client = await agent_client("write")
    for body in ({"name": "   "}, {"name": "x" * 101}, {"name": "A", "type": "transfer"}, {}):
        assert (await client.post(URL, json=body)).status_code == 422, body


async def test_read_key_cannot_create(db, agent_client):
    client = await agent_client("read")
    res = await client.post(URL, json={"name": "Friends"})
    assert res.status_code == 403
    assert await named(db, client.user.id, "Friends") == []


async def test_replay_with_the_same_idempotency_key_creates_one(db, agent_client):
    client = await agent_client("write")
    headers = {"Idempotency-Key": "cat-1"}
    first = await client.post(URL, json={"name": "Friends"}, headers=headers)
    second = await client.post(URL, json={"name": "Friends"}, headers=headers)
    assert first.status_code == 201 and second.status_code == 201
    assert second.json() == first.json()
    assert len(await named(db, client.user.id, "Friends")) == 1
    other = await client.post(URL, json={"name": "Trips"}, headers=headers)
    assert other.status_code == 409


async def test_undo_deletes_an_unused_category(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    made = (await client.post(URL, json={"name": "Friends"})).json()
    res = await client.post(UNDO, json={"token": made["undo_token"]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["action"] == "category.create" and body["restored"] == 1 and body["refused"] == 0
    assert body["rows"][0]["entity_type"] == "category" and body["rows"][0]["status"] == "removed"
    assert await named(db, uid, "Friends") == []
    audit_rows = (
        (await db.execute(select(AuditLog).where(AuditLog.action == "category.undo"))).scalars().all()
    )
    assert len(audit_rows) == 1
    again = await client.post(UNDO, json={"token": made["undo_token"]})
    assert again.status_code == 409


async def test_undo_is_refused_when_the_category_is_in_use(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    acct = await helpers.account(db, uid)

    async def used_by(kind: str) -> None:
        made = (await client.post(URL, json={"name": f"In use {kind}"})).json()
        cid = made["id"]
        if kind == "transaction":
            await helpers.txn(db, uid, acct, "-5.00", category_id=cid)
        elif kind == "rule":
            db.add(
                CategorizationRule(
                    user_id=uid,
                    match_field="merchant_raw",
                    match_type="contains",
                    pattern="SHOP",
                    category_id=cid,
                    created_by=RuleAuthor.AGENT.value,
                )
            )
        elif kind == "budget":
            db.add(
                Budget(
                    user_id=uid,
                    name="Cap",
                    amount=Decimal("10"),
                    category_id=cid,
                    period="monthly",
                    start_date=dt.date(2026, 1, 1),
                )
            )
        else:
            db.add(Category(user_id=uid, name="Child", type="expense", parent_id=cid))
        await db.flush()
        res = await client.post(UNDO, json={"token": made["undo_token"]})
        assert res.status_code == 409 and "in use" in res.json()["detail"], (kind, res.text)
        assert len(await named(db, uid, f"In use {kind}")) == 1

    for kind in ("transaction", "rule", "budget", "child"):
        await used_by(kind)
    count = await db.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.action == "category.undo")
    )
    assert count == 0


async def test_undo_leaves_a_category_the_user_renamed(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    made = (await client.post(URL, json={"name": "Friends"})).json()
    row = (await named(db, uid, "Friends"))[0]
    row.name = "Close friends"
    await db.flush()
    res = await client.post(UNDO, json={"token": made["undo_token"]})
    assert res.status_code == 200
    assert res.json()["refused"] == 1 and res.json()["rows"][0]["status"] == "changed_since"
    assert len(await named(db, uid, "Close friends")) == 1
