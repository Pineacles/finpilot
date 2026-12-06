"""Budget preview and apply: the server computes the diff, apply writes exactly that diff, undo takes it
back. Synthetic data only."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import func, select

from app.models.audit import AuditLog
from app.models.planning import Budget
from app.services.agent import limits, ratelimit
from tests.api.agent import helpers

PREVIEW = "/api/agent/budgets/preview"
APPLY = "/api/agent/budgets/apply"


async def budget(db, uid, name, amount, category_id=None, period="monthly", currency="CHF") -> Budget:
    row = Budget(
        user_id=uid,
        name=name,
        amount=Decimal(amount),
        category_id=category_id,
        period=period,
        currency=currency,
        start_date=dt.date(2026, 1, 1),
    )
    db.add(row)
    await db.flush()
    return row


async def amounts(db, uid) -> dict[str, Decimal]:
    db.expire_all()
    rows = (await db.execute(select(Budget).where(Budget.user_id == uid))).scalars()
    return {b.name: b.amount for b in rows}


async def setup(db, agent_client, scope="write"):
    client = await agent_client(scope)
    uid = client.user.id
    food = await helpers.category(db, uid, "Food")
    fun = await helpers.category(db, uid, "Fun")
    return client, uid, food, fun


async def test_preview_math_and_nothing_written(db, agent_client):
    client, uid, food, fun = await setup(db, agent_client)
    b_food = await budget(db, uid, "Food", "400.00", food.id)
    await budget(db, uid, "Weekly", "12.00", None, period="weekly")
    await budget(db, uid, "Yearly", "1200.00", None, period="yearly")
    res = await client.post(
        PREVIEW,
        json={
            "changes": [
                {"op": "set", "category": "food", "amount": "450.50"},  # case-insensitive name, update
                {"op": "set", "category_id": fun.id, "amount": 100},  # create
                {"op": "delete", "overall": True, "period": "weekly"},
                {"op": "set", "budget_id": b_food.id, "amount": "450.50"},  # same budget as line 0
            ]
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["diff_hash"] is None and body["errors"] == ["line 3: the same budget as line 0"]
    lines = body["lines"]
    assert lines[0]["action"] == "update" and lines[0]["before"] == 400.0 and lines[0]["after"] == 450.5
    assert lines[1]["action"] == "create" and lines[1]["before"] is None and lines[1]["name"] == "Fun"
    assert lines[1]["currency"] == "CHF"
    assert lines[2]["action"] == "delete" and lines[2]["after"] is None

    ok = await client.post(
        PREVIEW,
        json={
            "changes": [
                {"op": "set", "category": "food", "amount": "450.50"},
                {"op": "set", "category_id": fun.id, "amount": 100},
                {"op": "delete", "overall": True, "period": "weekly"},
            ]
        },
    )
    ok_body = ok.json()
    assert ok_body["errors"] == [] and len(ok_body["diff_hash"]) == 64
    # before: 400 + 12*52/12 (=52) + 1200/12 (=100) = 552; after: 450.5 + 100 + 100 = 650.5
    assert ok_body["totals"] == [{"currency": "CHF", "before": 552.0, "after": 650.5, "change": 98.5}]
    assert await amounts(db, uid) == {
        "Food": Decimal("400.00"),
        "Weekly": Decimal("12.00"),
        "Yearly": Decimal("1200.00"),
    }
    assert (
        await db.execute(select(func.count()).select_from(AuditLog).where(AuditLog.user_id == uid))
    ).scalar() == 0


async def test_apply_writes_exactly_the_diff_audits_and_undoes(db, agent_client):
    client, uid, food, fun = await setup(db, agent_client)
    await budget(db, uid, "Food", "400.00", food.id)
    await budget(db, uid, "Old", "50.00", None, period="yearly")
    changes = [
        {"op": "set", "category": "Food", "amount": "425.25"},
        {"op": "set", "category": "Fun", "amount": "80"},
        {"op": "delete", "overall": True, "period": "yearly"},
    ]
    preview = (await client.post(PREVIEW, json={"changes": changes})).json()
    res = await client.post(
        APPLY, json={"changes": changes, "diff_hash": preview["diff_hash"], "note": "monthly review"}
    )
    assert res.status_code == 200, res.text
    out = res.json()
    assert (out["created"], out["updated"], out["deleted"], out["unchanged"]) == (1, 1, 1, 0)
    assert out["totals"] == preview["totals"] and len(out["audit_ids"]) == 3
    assert await amounts(db, uid) == {"Food": Decimal("425.25"), "Fun": Decimal("80.00")}
    rows = (
        (await db.execute(select(AuditLog).where(AuditLog.user_id == uid).order_by(AuditLog.id)))
        .scalars()
        .all()
    )
    assert [r.action for r in rows] == ["budget.update", "budget.create", "budget.delete"]
    assert all(r.actor_kind == "agent" and r.agent_key_id and r.entity_type == "budget" for r in rows)
    assert rows[0].before == {"amount": "400.00"} and rows[0].after["amount"] == "425.25"
    assert rows[0].after["note"] == "monthly review"
    # the new budget starts on the first of the month and is the dashboard's own row
    fun_row = (
        await db.execute(select(Budget).where(Budget.name == "Fun", Budget.user_id == uid))
    ).scalar_one()
    assert fun_row.start_date.day == 1 and fun_row.period == "monthly"

    undone = await client.post("/api/agent/undo", json={"token": out["undo_token"]})
    assert undone.status_code == 200, undone.text
    result = undone.json()
    assert result["restored"] == 3 and result["refused"] == 0
    assert {r["status"] for r in result["rows"]} == {"restored", "removed"}
    assert await amounts(db, uid) == {"Food": Decimal("400.00"), "Old": Decimal("50.00")}
    old = (await db.execute(select(Budget).where(Budget.name == "Old", Budget.user_id == uid))).scalar_one()
    assert old.period == "yearly" and old.category_id is None and old.start_date == dt.date(2026, 1, 1)
    again = await client.post("/api/agent/undo", json={"token": out["undo_token"]})
    assert again.status_code == 409


async def test_undo_refuses_a_budget_changed_since(db, agent_client):
    client, uid, food, _ = await setup(db, agent_client)
    row = await budget(db, uid, "Food", "400.00", food.id)
    changes = [{"op": "set", "budget_id": row.id, "amount": "500"}]
    h = (await client.post(PREVIEW, json={"changes": changes})).json()["diff_hash"]
    token = (await client.post(APPLY, json={"changes": changes, "diff_hash": h})).json()["undo_token"]
    row.amount = Decimal("999.00")  # the user edits it in the dashboard afterwards
    await db.flush()
    result = (await client.post("/api/agent/undo", json={"token": token})).json()
    assert result["refused"] == 1 and result["rows"][0]["status"] == "changed_since"
    assert (await amounts(db, uid))["Food"] == Decimal("999.00")


async def test_hash_mismatch_is_refused_and_binds_changes_and_state(db, agent_client):
    client, uid, food, _ = await setup(db, agent_client)
    row = await budget(db, uid, "Food", "400.00", food.id)
    changes = [{"op": "set", "category": "Food", "amount": "450"}]
    h = (await client.post(PREVIEW, json={"changes": changes})).json()["diff_hash"]
    # other amount than the one shown
    other = await client.post(
        APPLY, json={"changes": [{"op": "set", "category": "Food", "amount": "4500"}], "diff_hash": h}
    )
    assert other.status_code == 409
    # a made-up hash
    assert (await client.post(APPLY, json={"changes": changes, "diff_hash": "0" * 64})).status_code == 409
    # a malformed hash
    assert (await client.post(APPLY, json={"changes": changes, "diff_hash": "xyz"})).status_code == 422
    # the budget moved since the preview: stale
    row.amount = Decimal("401.00")
    await db.flush()
    assert (await client.post(APPLY, json={"changes": changes, "diff_hash": h})).status_code == 409
    assert (await amounts(db, uid))["Food"] == Decimal("401.00")


async def test_hash_is_bound_to_the_user(db, agent_client):
    a, uid_a, food_a, _ = await setup(db, agent_client)
    b, uid_b, food_b, _ = await setup(db, agent_client)
    await budget(db, uid_a, "Food", "400.00", food_a.id)
    await budget(db, uid_b, "Food", "400.00", food_b.id)
    changes = [{"op": "set", "category": "Food", "amount": "450"}]
    ha = (await a.post(PREVIEW, json={"changes": changes})).json()["diff_hash"]
    hb = (await b.post(PREVIEW, json={"changes": changes})).json()["diff_hash"]
    assert ha != hb
    assert (await b.post(APPLY, json={"changes": changes, "diff_hash": ha})).status_code == 409
    assert (await amounts(db, uid_b))["Food"] == Decimal("400.00")


async def test_apply_with_errors_changes_nothing(db, agent_client):
    client, uid, food, _ = await setup(db, agent_client)
    await budget(db, uid, "Food", "400.00", food.id)
    changes = [
        {"op": "set", "category": "Food", "amount": "450"},
        {"op": "set", "category": "Nope", "amount": "10"},
        {"op": "delete", "budget_id": "00000000-0000-4000-8000-000000000001"},
    ]
    p = (await client.post(PREVIEW, json={"changes": changes})).json()
    assert len(p["errors"]) == 2 and p["diff_hash"] is None
    res = await client.post(APPLY, json={"changes": changes, "diff_hash": "a" * 64})
    assert res.status_code == 422 and "line 1" in res.json()["detail"]
    assert await amounts(db, uid) == {"Food": Decimal("400.00")}


async def test_other_users_data_is_unreachable(db, agent_client):
    client, uid, _, _ = await setup(db, agent_client)
    other, uid2, food2, _ = await setup(db, agent_client)
    theirs = await budget(db, uid2, "Theirs", "10.00", food2.id)
    p = (
        await client.post(
            PREVIEW,
            json={
                "changes": [
                    {"op": "delete", "budget_id": theirs.id},
                    {"op": "set", "category_id": food2.id, "amount": "5"},
                ]
            },
        )
    ).json()
    assert p["errors"] == ["line 0: no such budget", "line 1: no such category"]
    assert await amounts(db, uid2) == {"Theirs": Decimal("10.00")}


async def test_ambiguous_and_duplicate_lines_are_errors(db, agent_client):
    client, uid, food, _ = await setup(db, agent_client)
    await budget(db, uid, "Food A", "10.00", food.id)
    await budget(db, uid, "Food B", "20.00", food.id)
    await helpers.category(db, uid, "food")  # same name, other row
    p = (
        await client.post(
            PREVIEW,
            json={
                "changes": [
                    {"op": "set", "category_id": food.id, "amount": "1"},
                    {"op": "set", "category": "Food", "amount": "1"},
                    {"op": "set", "overall": True, "amount": "1"},
                    {"op": "set", "overall": True, "amount": "2"},
                ]
            },
        )
    ).json()
    assert p["errors"] == [
        "line 0: several budgets match: use budget_id",
        "line 1: several categories have that name: use category_id",
        "line 3: the same new budget as line 2",
    ]


async def test_unchanged_line_writes_nothing_and_idempotency_replays(db, agent_client):
    client, uid, food, fun = await setup(db, agent_client)
    await budget(db, uid, "Food", "400.00", food.id)
    changes = [
        {"op": "set", "category": "Food", "amount": "400"},
        {"op": "set", "category": "Fun", "amount": "10"},
    ]
    p = (await client.post(PREVIEW, json={"changes": changes})).json()
    assert [ln["action"] for ln in p["lines"]] == ["unchanged", "create"]
    body = {"changes": changes, "diff_hash": p["diff_hash"]}
    first = await client.post(APPLY, json=body, headers={"Idempotency-Key": "k-1"})
    second = await client.post(APPLY, json=body, headers={"Idempotency-Key": "k-1"})
    assert first.status_code == second.status_code == 200 and first.json() == second.json()
    assert first.json()["unchanged"] == 1 and len(first.json()["audit_ids"]) == 1
    count = (await db.execute(select(func.count()).select_from(Budget).where(Budget.user_id == uid))).scalar()
    assert count == 2  # replayed, not applied twice
    different = {"changes": changes[:1], "diff_hash": p["diff_hash"]}
    assert (await client.post(APPLY, json=different, headers={"Idempotency-Key": "k-1"})).status_code == 409
    # without a key a repeat is stale (the new budget exists now), never a duplicate
    stale = await client.post(APPLY, json=body)
    assert stale.status_code == 409
    count = (await db.execute(select(func.count()).select_from(Budget).where(Budget.user_id == uid))).scalar()
    assert count == 2


async def test_scope_and_auth(db, agent_client, client):
    body = {"changes": [{"op": "delete", "overall": True}]}
    for scope in ("read", "ingest"):
        c = await agent_client(scope)
        assert (await c.post(PREVIEW, json=body)).status_code == 403
        assert (await c.post(APPLY, json={**body, "diff_hash": "a" * 64})).status_code == 403
    assert (await client.post(PREVIEW, json=body)).status_code == 401


async def test_limits_and_bounds(db, agent_client):
    client, uid, food, _ = await setup(db, agent_client)
    line = {"op": "set", "overall": True, "amount": "1"}
    assert (await client.post(PREVIEW, json={"changes": [line] * limits.MAX_BUDGET_LINES})).status_code == 200
    assert (
        await client.post(PREVIEW, json={"changes": [line] * (limits.MAX_BUDGET_LINES + 1)})
    ).status_code == 422
    assert (await client.post(PREVIEW, json={"changes": []})).status_code == 422
    top = {"op": "set", "overall": True, "amount": "1000000"}
    assert (await client.post(PREVIEW, json={"changes": [top]})).status_code == 200
    for amount in ("1000000.01", "-1", "NaN", "1e12", True):
        res = await client.post(PREVIEW, json={"changes": [{**line, "amount": amount}]})
        assert res.status_code == 422, amount
    bad_shapes = [
        {"op": "set", "amount": "1"},  # names no budget
        {"op": "set", "overall": True, "category": "Food", "amount": "1"},  # names two
        {"op": "set", "overall": True},  # no amount
        {"op": "delete", "overall": True, "amount": "1"},
        {"op": "set", "overall": True, "amount": "1", "extra": 1},
        {"op": "set", "overall": True, "amount": "1", "period": "daily"},
        {"op": "drop", "overall": True},
    ]
    for shape in bad_shapes:
        assert (await client.post(PREVIEW, json={"changes": [shape]})).status_code == 422, shape


async def test_write_rate_limit_applies(db, agent_client, monkeypatch):
    monkeypatch.setattr(limits, "WRITE_PER_MINUTE", 2)
    ratelimit.reset()
    client, *_ = await setup(db, agent_client)
    body = {"changes": [{"op": "set", "overall": True, "amount": "1"}]}
    assert (await client.post(PREVIEW, json=body)).status_code == 200
    assert (await client.post(PREVIEW, json=body)).status_code == 200
    assert (await client.post(PREVIEW, json=body)).status_code == 429
    ratelimit.reset()


async def test_undo_delete_needs_the_category_and_stays_gone_if_recreated(db, agent_client):
    client, uid, food, _ = await setup(db, agent_client)
    row = await budget(db, uid, "Food", "400.00", food.id)
    changes = [{"op": "delete", "budget_id": row.id}]
    h = (await client.post(PREVIEW, json={"changes": changes})).json()["diff_hash"]
    token = (await client.post(APPLY, json={"changes": changes, "diff_hash": h})).json()["undo_token"]
    await db.delete(food)  # the category is removed meanwhile
    await db.flush()
    result = (await client.post("/api/agent/undo", json={"token": token})).json()
    assert result["restored"] == 0 and result["rows"][0]["status"] == "gone"
