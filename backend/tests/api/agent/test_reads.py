"""The read routes that only wrap a service: categories, accounts, cards, planning, portfolio, watchlist."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from app.models.ledger import CardStatement
from app.models.planning import Milestone, RecurringExpense, SavingsGoal
from tests.api.agent import helpers

D = dt.date


async def test_categories_accounts_and_cards(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    parent = await helpers.category(db, uid, "Food")
    await helpers.category(db, uid, "Pay", "income")
    card = await helpers.account(db, uid, "Visa", kind="card", institution="viseca")
    await helpers.txn(db, uid, card, "-40.00", status="pending", source="live", amount_estimated=True)
    db.add(
        CardStatement(
            user_id=uid, card_account_id=card.id, bill_date=D(2026, 3, 20), amount_due=Decimal("700.00"),
            items_total=Decimal("700.00"), difference=Decimal("0"), status="matched",
        )
    )  # fmt: skip
    await db.flush()

    cats = (await client.get("/api/agent/categories")).json()
    assert [c["name"] for c in cats["items"]] == ["Food", "Pay"] and cats["items"][0]["id"] == parent.id
    (account,) = (await client.get("/api/agent/accounts")).json()["items"]
    assert account["owed"] == 40.0 and account["currency"] == "CHF" and account["type"] == "credit_card"
    bills = (await client.get("/api/agent/cards/statements")).json()
    (bill,) = bills["items"]
    assert (bill["card_name"], bill["currency"], bill["status"], bill["amount_due"]) == (
        "Visa",
        "CHF",
        "matched",
        700.0,
    )
    assert (await client.get("/api/agent/cards/statements?status=mismatch")).json()["total"] == 0
    assert (await client.get(f"/api/agent/cards/statements?card_id={card.id}")).json()["total"] == 1
    assert (await client.get("/api/agent/cards/statements?card_id=nope")).status_code == 404


async def test_planning_reads(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    db.add_all(
        [
            SavingsGoal(user_id=uid, name="Trip", target_amount=Decimal("1000"), currency="CHF"),
            Milestone(user_id=uid, name="Emergency fund"),
            RecurringExpense(
                user_id=uid,
                name="Rent",
                amount=Decimal("1500"),
                frequency="monthly",
                next_due_date=D(2026, 4, 1),
            ),
        ]
    )
    await db.flush()
    goals = (await client.get("/api/agent/goals")).json()
    assert (
        goals["total"] == 1
        and goals["items"][0]["currency"] == "CHF"
        and goals["items"][0]["target_amount"] == 1000.0
    )
    milestone = (await client.get("/api/agent/milestones")).json()["items"][0]
    assert (milestone["name"], milestone["currency"]) == ("Emergency fund", "CHF")
    recurring = (await client.get("/api/agent/recurring")).json()["items"]
    assert recurring[0]["name"] == "Rent" and recurring[0]["currency"] == "CHF"
    assert (await client.get("/api/agent/budgets")).json()["items"] == []


async def test_portfolio_and_watchlist_reads(db, agent_client):
    client = await agent_client("read")
    portfolio = (await client.get("/api/agent/portfolio")).json()
    assert (
        portfolio["positions"] == [] and portfolio["base_currency"] == "CHF" and portfolio["total_value"] == 0
    )
    assert (await client.get("/api/agent/watchlist")).json()["items"] == []
    assert (await client.get("/api/agent/portfolio/imports/profiles")).status_code == 200
    assert (await client.get("/api/agent/portfolio/imports/symbol-map")).json() == {}


async def test_the_old_routes_are_gone(agent_client):
    client = await agent_client("write")
    for method, path in (
        ("GET", "/api/agent/summary/financial"),
        ("POST", "/api/agent/categorize"),
        ("POST", "/api/agent/import"),
        ("POST", "/api/agent/trades"),
        ("POST", "/api/agent/budgets"),
        ("POST", "/api/agent/goals"),
        ("POST", "/api/agent/merchants"),
        ("POST", "/api/agent/watchlist"),
        ("POST", "/api/agent/accounts/x/set-balance"),
        ("PATCH", "/api/agent/accounts/x/settlement-patterns"),
    ):
        assert (await client.request(method, path)).status_code in (404, 405), (method, path)
