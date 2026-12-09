"""Agent API: loan and purchase scenarios (list, calculate without saving, save with undo). Synthetic data only."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import select

from app.core.clock import today
from app.models.audit import AuditLog
from app.models.planning import LoanScenario
from tests.api.agent import helpers

LOANS = "/api/agent/loans"
UNDO = "/api/agent/undo"
BODY = {"price": "30000", "down_payment": "6000", "interest_pct": "4.5", "term_months": 48}


async def seed_income(db, uid):
    """Six complete months of 5000 salary and 3000 spending, 4000 in the bank."""
    acct = await helpers.account(db, uid, opening_balance=Decimal("4000"))
    salary = await helpers.category(db, uid, "Salary", "income")
    food = await helpers.category(db, uid, "Food")
    month = today().replace(day=1)
    for _ in range(6):  # the six complete months before this one
        month = (month - dt.timedelta(days=1)).replace(day=1)
        await helpers.txn(
            db, uid, acct, "5000", merchant="Employer", date=month.replace(day=25), category_id=salary.id
        )
        await helpers.txn(
            db, uid, acct, "-3000", merchant="Everything", date=month.replace(day=10), category_id=food.id
        )


async def rows(db, uid) -> list[LoanScenario]:
    db.expire_all()
    return list((await db.execute(select(LoanScenario).where(LoanScenario.user_id == uid))).scalars())


async def test_calculate_matches_the_dashboard_and_adds_shares_without_saving(db, auth_client, key_for):
    uid = auth_client.user.id
    await seed_income(db, uid)
    agent = await key_for(auth_client.user, "read")
    res = await agent.post(f"{LOANS}/calculate", json=BODY)
    assert res.status_code == 200, res.text
    out = res.json()
    ui = (await auth_client.post("/api/dashboard/loans/calc", json=BODY)).json()
    for key, value in ui.items():
        assert out[key] == value, key
    assert out["currency"] and out["price"] == 30000.0
    assert out["net_salary"] == 5000.0 and out["spending"] == 3000.0 and out["free_before"] == 2000.0
    assert out["instalment_share_of_income_pct"] == round(out["instalment"] / 5000 * 100, 1)
    assert out["total_monthly_share_of_free_cash_flow_pct"] == round(out["total_monthly"] / 2000 * 100, 1)
    assert out["total_paid_to_lender"] == round(30000 + out["total_interest"], 2)
    assert out["total_cost_with_running"] == out["total_paid_to_lender"]  # no running costs given
    assert await rows(db, uid) == []


async def test_shares_are_null_without_income_and_overrides_win(db, agent_client):
    client = await agent_client("read")
    res = await client.post(f"{LOANS}/calculate", json=BODY)
    assert res.status_code == 200
    assert res.json()["instalment_share_of_income_pct"] is None
    assert res.json()["instalment_share_of_free_cash_flow_pct"] is None
    over = await client.post(
        f"{LOANS}/calculate",
        json={**BODY, "net_salary_monthly": "4000", "spending_monthly": "3000", "insurance_monthly": "100"},
    )
    out = over.json()
    assert out["free_before"] == 1000.0 and out["instalment_share_of_free_cash_flow_pct"] is not None
    assert out["total_cost_with_running"] == round(out["total_paid_to_lender"] + 100 * 48, 2)
    bad = await client.post(f"{LOANS}/calculate", json={**BODY, "down_payment": "40000"})
    assert bad.status_code == 422
    assert (await client.post(f"{LOANS}/calculate", json={"price": "5"})).status_code == 422


async def test_save_list_audit_replay_and_undo(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    headers = {"Idempotency-Key": "loan-1"}
    first = await client.post(LOANS, json={"name": "Car", **BODY}, headers=headers)
    second = await client.post(LOANS, json={"name": "Car", **BODY}, headers=headers)
    assert first.status_code == 201, first.text
    assert first.json() == second.json() and len(await rows(db, uid)) == 1
    made = first.json()
    assert (
        made["name"] == "Car"
        and made["result"]["financed"] == 24000.0
        and made["undo_token"].startswith("undo_")
    )
    listed = (await client.get(LOANS)).json()
    assert listed["total"] == 1 and listed["items"][0]["id"] == made["id"]
    assert "total_cost_with_running" in listed["items"][0]["result"]
    audit = (await db.execute(select(AuditLog).where(AuditLog.action == "loan.create"))).scalars().all()
    assert len(audit) == 1 and audit[0].entity_id == made["id"]
    undone = await client.post(UNDO, json={"token": made["undo_token"]})
    assert undone.json()["rows"][0] == {
        "entity_type": "loan_scenario",
        "id": made["id"],
        "status": "removed",
        "fields": undone.json()["rows"][0]["fields"],
    }
    assert await rows(db, uid) == []


async def test_undo_is_refused_when_the_dashboard_edited_the_scenario(db, auth_client, key_for):
    agent = await key_for(auth_client.user, "write")
    made = (await agent.post(LOANS, json={"name": "Car", **BODY})).json()
    edited = await auth_client.put(
        f"/api/dashboard/loans/{made['id']}", json={"name": "Car", **{**BODY, "price": "31000"}}
    )
    assert edited.status_code == 200, edited.text
    undone = await agent.post(UNDO, json={"token": made["undo_token"]})
    assert undone.json()["refused"] == 1 and undone.json()["rows"][0]["status"] == "changed_since"
    assert len(await rows(db, auth_client.user.id)) == 1


async def test_save_validation_scope_and_isolation(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    for body in (
        BODY,
        {"name": "", **BODY},
        {"name": "X", **{**BODY, "down_payment": "99999"}},
        {"name": "X", **{**BODY, "term_months": 0}},
    ):
        assert (await client.post(LOANS, json=body)).status_code == 422, body
    reader = await agent_client("read")
    assert (await reader.post(LOANS, json={"name": "Car", **BODY})).status_code == 403
    assert await rows(db, reader.user.id) == []
    made = (await client.post(LOANS, json={"name": "Car", **BODY})).json()
    assert (await reader.get(LOANS)).json()["items"] == []
    assert (await reader.post(UNDO, json={"token": made["undo_token"]})).status_code in (403, 404)
    assert (
        await (await agent_client("write")).post(UNDO, json={"token": made["undo_token"]})
    ).status_code == 404
    assert len(await rows(db, uid)) == 1
