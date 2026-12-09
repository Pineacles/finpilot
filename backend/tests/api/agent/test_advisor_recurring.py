"""Agent API: detect, track, change and stop recurring payments, with undo. Synthetic data only."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import func, select

from app.core.clock import today
from app.models.audit import AuditLog
from app.models.planning import RecurringExpense
from tests.api.agent import helpers

URL = "/api/agent/recurring"
UNDO = "/api/agent/undo"


async def seed_streamy(db, uid, merchant="Streamy", amount="-12.90", count=4):
    acct = await helpers.account(db, uid)
    for i in range(count):  # every 30 days, the last one 10 days ago
        await helpers.txn(
            db, uid, acct, amount, merchant=merchant, date=today() - dt.timedelta(days=10 + 30 * i)
        )
    return acct


async def rows(db, uid) -> list[RecurringExpense]:
    db.expire_all()
    return list((await db.execute(select(RecurringExpense).where(RecurringExpense.user_id == uid))).scalars())


async def tracked(client, db, name="Gym", amount="30.00", **extra) -> dict:
    body = {"name": name, "amount": amount, "frequency": "monthly", "next_due_date": "2027-01-05", **extra}
    res = await client.post(URL, json=body)
    assert res.status_code == 201, res.text
    return res.json()


async def test_detected_lists_candidates_with_cadence_and_confidence(db, agent_client):
    client = await agent_client("read")
    await seed_streamy(db, client.user.id)
    res = await client.get(f"{URL}/detected")
    assert res.status_code == 200, res.text
    item = res.json()["items"][0]
    assert item["merchant"] == "Streamy" and item["amount"] == 12.9 and item["frequency"] == "monthly"
    assert item["occurrences"] == 4 and item["confidence"] == "medium"
    assert item["last_date"] == str(today() - dt.timedelta(days=10))
    assert item["next_due_date"] > item["last_date"]


async def test_detected_is_per_user(db, agent_client):
    other = await agent_client("write")
    await seed_streamy(db, other.user.id)
    client = await agent_client("read")
    assert (await client.get(f"{URL}/detected")).json()["items"] == []


async def test_track_from_a_detected_candidate_then_it_is_not_proposed_again(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    await seed_streamy(db, uid)
    res = await client.post(URL, json={"from_detected": "streamy"})
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["name"] == "Streamy" and body["amount"] == 12.9 and body["frequency"] == "monthly"
    assert body["active"] is True and body["undo_token"].startswith("undo_")
    assert [r.name for r in await rows(db, uid)] == ["Streamy"]
    assert (await client.get(f"{URL}/detected")).json()["items"] == []
    listed = (await client.get(URL)).json()["items"]
    assert [r["id"] for r in listed] == [body["id"]]
    audit = (await db.execute(select(AuditLog).where(AuditLog.action == "recurring.create"))).scalars().all()
    assert len(audit) == 1 and audit[0].entity_id == body["id"]


async def test_body_overrides_the_detected_values_and_unknown_candidates_are_404(db, agent_client):
    client = await agent_client("write")
    await seed_streamy(db, client.user.id)
    res = await client.post(URL, json={"from_detected": "Streamy", "amount": "14.50", "name": "Streamy Plus"})
    assert res.status_code == 201 and res.json()["amount"] == 14.5 and res.json()["name"] == "Streamy Plus"
    missing = await client.post(URL, json={"from_detected": "Nothing like it"})
    assert missing.status_code == 404


async def test_explicit_create_validates_and_refuses_duplicates_and_foreign_categories(db, agent_client):
    client = await agent_client("write")
    first = await tracked(client, db, "Gym")
    dup = await client.post(URL, json={"name": "gYm", "amount": "5", "next_due_date": "2027-02-01"})
    assert dup.status_code == 409 and first["id"] in dup.json()["detail"]
    for body in (
        {"name": "A"},
        {"name": "A", "amount": "0", "next_due_date": "2027-02-01"},
        {"name": "A", "amount": "5", "next_due_date": "2027-02-01", "frequency": "daily"},
        {"amount": "5", "next_due_date": "2027-02-01"},
    ):
        assert (await client.post(URL, json=body)).status_code == 422, body
    other = await agent_client("write")
    foreign = await helpers.category(db, other.user.id, "Foreign")
    res = await client.post(
        URL, json={"name": "B", "amount": "5", "next_due_date": "2027-02-01", "category_id": foreign.id}
    )
    assert res.status_code == 404
    assert [r.name for r in await rows(db, client.user.id)] == ["Gym"]


async def test_read_key_cannot_write(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    assert (
        await client.post(URL, json={"name": "A", "amount": "5", "next_due_date": "2027-02-01"})
    ).status_code == 403
    assert (await client.patch(f"{URL}/x", json={"active": False})).status_code == 403
    assert (await client.delete(f"{URL}/x")).status_code == 403
    assert await rows(db, uid) == []


async def test_replay_with_the_same_key_creates_one(db, agent_client):
    client = await agent_client("write")
    headers = {"Idempotency-Key": "rec-1"}
    body = {"name": "Gym", "amount": "30", "next_due_date": "2027-02-01"}
    first = await client.post(URL, json=body, headers=headers)
    second = await client.post(URL, json=body, headers=headers)
    assert first.status_code == second.status_code == 201 and first.json() == second.json()
    assert len(await rows(db, client.user.id)) == 1
    other = await client.post(URL, json={**body, "amount": "31"}, headers=headers)
    assert other.status_code == 409


async def test_undo_of_a_track_removes_it_unless_it_changed_since(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    made = await tracked(client, db, "Gym")
    res = await client.post(UNDO, json={"token": made["undo_token"]})
    assert res.status_code == 200 and res.json()["rows"][0] == {
        "entity_type": "recurring",
        "id": made["id"],
        "status": "removed",
        "fields": res.json()["rows"][0]["fields"],
    }
    assert await rows(db, uid) == []
    assert (await client.post(UNDO, json={"token": made["undo_token"]})).status_code == 409
    again = await tracked(client, db, "Gym 2")
    row = (await rows(db, uid))[0]
    row.amount = Decimal("99.00")  # the user changed it on the dashboard
    await db.flush()
    res = await client.post(UNDO, json={"token": again["undo_token"]})
    assert res.json()["refused"] == 1 and res.json()["rows"][0]["status"] == "changed_since"
    assert len(await rows(db, uid)) == 1


async def test_update_changes_fields_audits_and_undo_restores_only_what_still_matches(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    made = await tracked(client, db, "Gym", "30.00")
    res = await client.patch(
        f"{URL}/{made['id']}", json={"amount": "34.50", "frequency": "quarterly", "active": False}
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["amount"] == 34.5 and body["frequency"] == "quarterly" and body["active"] is False
    audit = (await db.execute(select(AuditLog).where(AuditLog.action == "recurring.update"))).scalars().all()
    assert len(audit) == 1 and set(audit[0].after) == {"amount", "frequency", "active"}
    row = (await rows(db, uid))[0]
    row.name = "Gym renamed"  # an unrelated field moved on: does not block the undo
    await db.flush()
    undone = await client.post(UNDO, json={"token": body["undo_token"]})
    assert undone.status_code == 200 and undone.json()["restored"] == 1
    row = (await rows(db, uid))[0]
    assert row.amount == Decimal("30.00") and row.frequency == "monthly" and row.active is True
    assert row.name == "Gym renamed"


async def test_update_undo_is_refused_for_a_field_that_moved_on(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    made = await tracked(client, db, "Gym", "30.00")
    res = await client.patch(f"{URL}/{made['id']}", json={"amount": "34.50"})
    row = (await rows(db, uid))[0]
    row.amount = Decimal("40.00")
    await db.flush()
    undone = await client.post(UNDO, json={"token": res.json()["undo_token"]})
    assert undone.json()["refused"] == 1 and undone.json()["rows"][0]["fields"] == ["amount"]
    assert (await rows(db, uid))[0].amount == Decimal("40.00")


async def test_update_can_clear_the_category_and_refuses_nulls_and_empty_bodies(db, agent_client):
    client = await agent_client("write")
    cat = await helpers.category(db, client.user.id, "Fitness")
    made = await tracked(client, db, "Gym", category_id=cat.id)
    assert made["category_name"] == "Fitness"
    cleared = await client.patch(f"{URL}/{made['id']}", json={"category_id": None})
    assert cleared.status_code == 200 and cleared.json()["category_id"] is None
    for body in ({}, {"amount": None}, {"name": None}, {"amount": "-1"}):
        assert (await client.patch(f"{URL}/{made['id']}", json=body)).status_code == 422, body


async def test_another_users_recurring_is_404(db, agent_client):
    owner = await agent_client("write")
    made = await tracked(owner, db, "Gym")
    client = await agent_client("write")
    assert (await client.patch(f"{URL}/{made['id']}", json={"active": False})).status_code == 404
    assert (await client.delete(f"{URL}/{made['id']}")).status_code == 404
    assert (await client.patch(f"{URL}/nope", json={"active": False})).status_code == 404
    assert (await rows(db, owner.user.id))[0].active is True
    stolen = await client.post(UNDO, json={"token": made["undo_token"]})
    assert stolen.status_code == 404


async def test_stop_removes_it_and_undo_recreates_it_with_the_same_id(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    cat = await helpers.category(db, uid, "Fitness")
    cat_id = cat.id
    made = await tracked(client, db, "Gym", "30.00", category_id=cat_id)
    res = await client.delete(f"{URL}/{made['id']}")
    assert res.status_code == 200 and res.json()["id"] == made["id"] and res.json()["amount"] == 30.0
    assert await rows(db, uid) == []
    audit = (await db.execute(select(AuditLog).where(AuditLog.action == "recurring.delete"))).scalars().all()
    assert len(audit) == 1
    undone = await client.post(UNDO, json={"token": res.json()["undo_token"]})
    assert undone.status_code == 200 and undone.json()["rows"][0]["status"] == "restored"
    back = (await rows(db, uid))[0]
    assert back.id == made["id"] and back.name == "Gym" and back.amount == Decimal("30.00")
    assert back.category_id == cat_id and back.next_due_date == dt.date(2027, 1, 5)


async def test_undo_of_a_stop_is_refused_when_its_category_is_gone_or_it_was_tracked_again(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    cat = await helpers.category(db, uid, "Fitness")
    made = await tracked(client, db, "Gym", category_id=cat.id)
    stopped = await client.delete(f"{URL}/{made['id']}")
    await db.delete(cat)
    await db.flush()
    gone = await client.post(UNDO, json={"token": stopped.json()["undo_token"]})
    assert gone.status_code == 200 and gone.json()["rows"][0]["status"] == "gone"
    assert await rows(db, uid) == []
    plain = await tracked(client, db, "Rent")
    stopped = await client.delete(f"{URL}/{plain['id']}")
    db.add(RecurringExpense(id=plain["id"], user_id=uid, name="Rent", amount=Decimal(1), frequency="monthly",
                            next_due_date=dt.date(2027, 1, 1)))  # fmt: skip
    await db.flush()
    taken = await client.post(UNDO, json={"token": stopped.json()["undo_token"]})
    assert taken.json()["rows"][0]["status"] == "changed_since"
    assert (
        await db.scalar(
            select(func.count()).select_from(RecurringExpense).where(RecurringExpense.user_id == uid)
        )
        == 1
    )
