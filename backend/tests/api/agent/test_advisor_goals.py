"""Agent API: savings goals and milestones (create, change, achieve) with undo. Synthetic data only."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import select

from app.models.audit import AuditLog
from app.models.planning import Milestone, SavingsGoal

GOALS = "/api/agent/goals"
MILESTONES = "/api/agent/milestones"
UNDO = "/api/agent/undo"


async def goal_rows(db, uid) -> list[SavingsGoal]:
    db.expire_all()
    return list((await db.execute(select(SavingsGoal).where(SavingsGoal.user_id == uid))).scalars())


async def milestone_rows(db, uid) -> list[Milestone]:
    db.expire_all()
    return list((await db.execute(select(Milestone).where(Milestone.user_id == uid))).scalars())


async def new_goal(client, **extra) -> dict:
    res = await client.post(
        GOALS, json={"name": "Holiday", "target_amount": "3000", "target_date": "2027-06-01", **extra}
    )
    assert res.status_code == 201, res.text
    return res.json()


async def test_create_goal_is_listed_audited_and_undoable(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    made = await new_goal(client)
    assert (
        made["name"] == "Holiday" and made["target_amount"] == 3000.0 and made["target_date"] == "2027-06-01"
    )
    assert made["undo_token"].startswith("undo_") and "progress_pct" in made
    listed = (await client.get(GOALS)).json()["items"]
    assert [g["id"] for g in listed] == [made["id"]]
    audit = (await db.execute(select(AuditLog).where(AuditLog.action == "goal.create"))).scalars().all()
    assert len(audit) == 1 and audit[0].entity_id == made["id"]
    undone = await client.post(UNDO, json={"token": made["undo_token"]})
    assert undone.status_code == 200 and undone.json()["rows"][0]["status"] == "removed"
    assert await goal_rows(db, uid) == []
    assert (await client.post(UNDO, json={"token": made["undo_token"]})).status_code == 409


async def test_goal_validation_scope_and_replay(db, agent_client):
    client = await agent_client("write")
    for body in ({"name": " ", "target_amount": "5"}, {"name": "A", "target_amount": "0"}, {"name": "A"}):
        assert (await client.post(GOALS, json=body)).status_code == 422, body
    headers = {"Idempotency-Key": "goal-1"}
    body = {"name": "Car", "target_amount": "9000"}
    first = await client.post(GOALS, json=body, headers=headers)
    second = await client.post(GOALS, json=body, headers=headers)
    assert first.json() == second.json() and len(await goal_rows(db, client.user.id)) == 1
    reader = await agent_client("read")
    assert (await reader.post(GOALS, json=body)).status_code == 403
    assert (await reader.patch(f"{GOALS}/x", json={"name": "B"})).status_code == 403
    assert (await reader.post(MILESTONES, json={"name": "M"})).status_code == 403
    assert (await reader.post(f"{MILESTONES}/x/achieve")).status_code == 403
    assert await goal_rows(db, reader.user.id) == []


async def test_update_goal_and_undo(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    made = await new_goal(client)
    res = await client.patch(f"{GOALS}/{made['id']}", json={"target_amount": "3500", "name": "Big holiday"})
    assert res.status_code == 200 and res.json()["target_amount"] == 3500.0
    audit = (await db.execute(select(AuditLog).where(AuditLog.action == "goal.update"))).scalars().all()
    assert len(audit) == 1 and set(audit[0].after) == {"target_amount", "name"}
    undone = await client.post(UNDO, json={"token": res.json()["undo_token"]})
    assert undone.json()["restored"] == 1
    row = (await goal_rows(db, uid))[0]
    assert row.target_amount == Decimal("3000.00") and row.name == "Holiday"


async def test_update_can_remove_the_date_and_refuses_nulls_and_empty_bodies(db, agent_client):
    client = await agent_client("write")
    made = await new_goal(client)
    cleared = await client.patch(f"{GOALS}/{made['id']}", json={"target_date": None})
    assert cleared.status_code == 200 and cleared.json()["target_date"] is None
    for body in ({}, {"name": None}, {"target_amount": None}, {"target_amount": "-3"}):
        assert (await client.patch(f"{GOALS}/{made['id']}", json=body)).status_code == 422, body


async def test_goal_undo_is_refused_when_the_row_moved_on(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    made = await new_goal(client)
    changed = await client.patch(f"{GOALS}/{made['id']}", json={"target_amount": "3500"})
    (row,) = await goal_rows(db, uid)
    row.target_amount = Decimal("4000.00")
    await db.flush()
    undone = await client.post(UNDO, json={"token": changed.json()["undo_token"]})
    assert undone.json()["refused"] == 1 and undone.json()["rows"][0]["status"] == "changed_since"
    created = await client.post(UNDO, json={"token": made["undo_token"]})
    assert created.json()["rows"][0]["status"] == "changed_since"  # no longer as created
    assert len(await goal_rows(db, uid)) == 1


async def test_another_users_goal_is_404(db, agent_client):
    owner = await agent_client("write")
    made = await new_goal(owner)
    client = await agent_client("write")
    assert (await client.patch(f"{GOALS}/{made['id']}", json={"name": "Mine"})).status_code == 404
    assert (await client.patch(f"{GOALS}/nope", json={"name": "Mine"})).status_code == 404
    assert (await goal_rows(db, owner.user.id))[0].name == "Holiday"
    assert (await client.post(UNDO, json={"token": made["undo_token"]})).status_code == 404


async def test_milestone_create_achieve_and_undo(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    res = await client.post(
        MILESTONES, json={"name": "First 50k", "target_net_worth": "50000", "target_date": "2028-01-01"}
    )
    assert res.status_code == 201, res.text
    made = res.json()
    assert made["achieved"] is False and made["target_net_worth"] == 50000.0 and made["currency"]
    done = await client.post(f"{MILESTONES}/{made['id']}/achieve")
    assert done.status_code == 200 and done.json()["achieved"] is True and done.json()["achieved_at"]
    assert (await client.post(f"{MILESTONES}/{made['id']}/achieve")).status_code == 409
    listed = (await client.get(MILESTONES)).json()["items"]
    assert listed[0]["achieved"] is True
    actions = {
        a.action for a in (await db.execute(select(AuditLog))).scalars() if a.action.startswith("milestone")
    }
    assert actions == {"milestone.create", "milestone.achieve"}
    undone = await client.post(UNDO, json={"token": done.json()["undo_token"]})
    assert undone.json()["restored"] == 1
    (row,) = await milestone_rows(db, uid)
    assert row.achieved is False and row.achieved_at is None
    removed = await client.post(UNDO, json={"token": made["undo_token"]})
    assert removed.json()["rows"][0]["status"] == "removed" and await milestone_rows(db, uid) == []


async def test_milestone_validation_replay_and_foreign_ids(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    for body in ({"name": ""}, {"name": "A", "target_savings": "0"}, {}):
        assert (await client.post(MILESTONES, json=body)).status_code == 422, body
    headers = {"Idempotency-Key": "ms-1"}
    first = await client.post(MILESTONES, json={"name": "A"}, headers=headers)
    second = await client.post(MILESTONES, json={"name": "A"}, headers=headers)
    assert first.json() == second.json() and len(await milestone_rows(db, uid)) == 1
    other = await agent_client("write")
    assert (await other.post(f"{MILESTONES}/{first.json()['id']}/achieve")).status_code == 404
    assert (await milestone_rows(db, uid))[0].achieved is False
    done = await client.post(f"{MILESTONES}/{first.json()['id']}/achieve")
    (row,) = await milestone_rows(db, uid)
    row.achieved_at = row.achieved_at + dt.timedelta(days=1)
    await db.flush()
    undone = await client.post(UNDO, json={"token": done.json()["undo_token"]})
    assert undone.json()["rows"][0]["status"] == "changed_since"
