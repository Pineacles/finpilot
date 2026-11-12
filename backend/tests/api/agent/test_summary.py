"""GET /api/agent/summary: transfers, settlements and void rows never count (ported from the old
financial-summary tests), balances still include transfers, and the totals equal the dashboard's."""

from __future__ import annotations

from decimal import Decimal

from app.core.clock import today as clock_today
from app.models.planning import Budget
from tests.api.agent import helpers


async def test_transfer_excluded_from_income_expenses_and_count(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    transfer = await helpers.category(db, uid, "Transfer", "transfer")
    groceries = await helpers.category(db, uid, "Groceries")
    month_start = clock_today().replace(day=1)
    # a card bill payment categorized as a transfer and a reimbursement from a person: not income or spending
    await helpers.txn(
        db, uid, acct, "-500.00", merchant="Card Bill", date=month_start, category_id=transfer.id
    )
    await helpers.txn(db, uid, acct, "50.00", merchant="Anna", date=month_start, category_id=transfer.id)
    await helpers.txn(db, uid, acct, "-50.00", merchant="Migros", date=month_start, category_id=groceries.id)
    await helpers.txn(db, uid, acct, "6000.00", merchant="Employer", date=month_start)

    body = (await client.get("/api/agent/summary")).json()

    assert body["income"] == 6000.0 and body["expenses"] == 50.0 and body["net"] == 5950.0
    assert body["transaction_count"] == 2
    assert [c["name"] for c in body["top_categories"]] == ["Groceries"]
    assert body["currency"] == "CHF"


async def test_all_spending_budget_still_drops_transfers(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    transfer = await helpers.category(db, uid, "Transfer", "transfer")
    month_start = clock_today().replace(day=1)
    db.add(
        Budget(user_id=uid, name="Overall", amount=Decimal("1000"), period="monthly", start_date=month_start)
    )
    await helpers.txn(
        db, uid, acct, "-500.00", merchant="Card Bill", date=month_start, category_id=transfer.id
    )
    await helpers.txn(db, uid, acct, "-30.00", merchant="Coop", date=month_start)

    body = (await client.get("/api/agent/summary")).json()

    assert [b["spent"] for b in body["budgets"]] == [30.0]


async def test_account_balance_still_includes_transfers(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    transfer = await helpers.category(db, uid, "Transfer", "transfer")
    await helpers.txn(db, uid, acct, "-500.00", merchant="Card Bill", category_id=transfer.id)

    body = (await client.get("/api/agent/summary")).json()

    (account,) = body["accounts"]
    assert (account["name"], account["type"], account["balance"], account["currency"]) == (
        "Bank",
        "bank",
        -500.0,
        "CHF",
    )


async def test_summary_totals_equal_the_dashboard_stats(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    day = clock_today().replace(day=1)
    await helpers.txn(db, uid, acct, "-20.00", date=day)
    await helpers.txn(db, uid, acct, "-5.00", date=day, status="void", void_reason="expired")

    from app.services import stats

    expected = (await stats.monthly_stats(db, uid))["summary"]
    body = (await client.get("/api/agent/summary")).json()
    assert body["expenses"] == float(expected["expenses"]) == 20.0


async def test_month_must_look_like_a_month(db, agent_client):
    client = await agent_client("read")
    assert (await client.get("/api/agent/summary?month=2026-13")).status_code == 400
    assert (await client.get("/api/agent/summary?month=2026-02")).status_code == 200
