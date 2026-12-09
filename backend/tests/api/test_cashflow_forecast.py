"""Cash-flow projection: balances 30/60/90 days ahead from recurring income, subscriptions, budgets.

Invented merchants and amounts only."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.models.categorization import Category
from app.models.ledger import Transaction
from app.models.planning import Budget
from app.services import cashflow_forecast, subscriptions, user_time
from tests.ingest.helpers import make_account

TODAY = dt.date(2026, 12, 9)
URL = "/api/dashboard/cashflow/forecast"


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    async def fake(db, user_id):
        return TODAY

    for mod in (cashflow_forecast, subscriptions, user_time):
        monkeypatch.setattr(mod, "user_today", fake)


async def _txn(db, uid, account_id, day, amount, merchant, category_id=None):
    db.add(
        Transaction(
            user_id=uid,
            account_id=account_id,
            date=day,
            booking_date=day,
            amount=Decimal(amount),
            currency="CHF",
            merchant=merchant,
            source="manual",
            category_id=category_id,
        )
    )
    await db.flush()


async def _world(db, uid):
    bank = await make_account(db, uid, name="Everyday")
    for m in (9, 10, 11):
        await _txn(db, uid, bank.id, dt.date(2026, m, 25), "4000.00", "Employer AG")
        await _txn(db, uid, bank.id, dt.date(2026, m, 3), "-10.00", "Streamly")
    await _txn(db, uid, bank.id, dt.date(2026, 12, 3), "-10.00", "Streamly")
    return bank


async def test_projects_income_subscriptions_and_balances(auth_client, db):
    uid = auth_client.user.id
    bank = await _world(db, uid)
    body = (await auth_client.get(URL)).json()
    start = 3 * 4000 - 4 * 10
    assert body["total"]["start"] == start and body["accounts"][0]["id"] == bank.id
    assert body["horizon_days"] == 90 and len(body["dates"]) == 91 and len(body["total"]["series"]) == 91
    kinds = {(e["date"], e["label"]): e["amount"] for e in body["events"]}
    assert kinds[("2026-12-25", "Employer AG")] == 4000.0
    assert kinds[("2027-01-03", "Streamly")] == -10.0
    # Everyday spending is zero here (nothing but recurring items in the history), so the balance is exact.
    series = body["total"]["series"]
    assert series[15] == start  # nothing until the 25th
    assert series[16] == start + 4000  # 25 December
    assert [m["days"] for m in body["total"]["milestones"]] == [30, 60, 90]
    assert body["total"]["milestones"][0]["balance"] == series[30]
    assert body["total"]["lowest"]["balance"] == min(series)
    assert {a["kind"] for a in body["assumptions"]} >= {
        "recurring_spending",
        "recurring_income",
        "everyday_spending",
        "scope",
    }


async def test_everyday_spending_follows_the_overall_budget(auth_client, db):
    uid = auth_client.user.id
    await _world(db, uid)
    db.add(
        Budget(
            user_id=uid,
            name="Month",
            amount=Decimal("1010.00"),
            currency="CHF",
            period="monthly",
            start_date=dt.date(2026, 1, 1),
        )
    )
    await db.flush()
    body = (await auth_client.get(URL)).json()
    series = body["total"]["series"]
    daily = series[1] - series[2]  # a day with no event
    expected = (Decimal(1010) - 10) * 12 / 365  # budget minus the 10 a month subscription
    assert abs(Decimal(str(daily)) - expected) < Decimal("0.02")
    assert any("overall budget" in a["text"] for a in body["assumptions"])


async def test_category_budget_and_unbudgeted_average(auth_client, db):
    uid = auth_client.user.id
    bank = await _world(db, uid)
    food = Category(user_id=uid, name="Food", type="expense")
    db.add(food)
    await db.flush()
    await _txn(db, uid, bank.id, dt.date(2026, 11, 20), "-90.00", "Corner Grocer", food.id)
    await _txn(db, uid, bank.id, dt.date(2026, 11, 21), "-30.00", "Hardware Hall")  # no category
    db.add(
        Budget(
            user_id=uid,
            category_id=food.id,
            name="Food",
            amount=Decimal("300.00"),
            currency="CHF",
            period="monthly",
            start_date=dt.date(2026, 1, 1),
        )
    )
    await db.flush()
    body = (await auth_client.get(URL)).json()
    series = body["total"]["series"]
    daily = Decimal(str(series[1] - series[2]))
    # 300 for food (the plan) plus the uncategorised 30 over 90 days, scaled to a month
    expected = (Decimal(300) + Decimal(30) * 30 / 90) * 12 / 365
    assert abs(daily - expected) < Decimal("0.02")


async def test_ignored_and_cancelled_subscriptions_are_not_projected(auth_client, db):
    uid = auth_client.user.id
    await _world(db, uid)
    await auth_client.post(
        "/api/dashboard/subscriptions/decision", json={"key": "streamly", "status": "ignored"}
    )
    body = (await auth_client.get(URL)).json()
    assert all(e["label"] != "Streamly" for e in body["events"])


async def test_no_accounts_and_no_history(auth_client):
    body = (await auth_client.get(URL)).json()
    assert body["total"] is None and body["accounts"] == [] and body["events"] == []


async def test_days_bounds(auth_client):
    assert (await auth_client.get(URL, params={"days": 30})).json()["horizon_days"] == 30
    assert (await auth_client.get(URL, params={"days": 91})).status_code == 422
    assert (await auth_client.get(URL, params={"days": 5})).status_code == 422


async def test_user_never_sees_another_users_money(auth_client, user, db):
    stranger = await user()
    s_bank = await make_account(db, stranger.id, name="Stranger Bank")
    await _txn(db, stranger.id, s_bank.id, dt.date(2026, 11, 1), "7777.00", "Secret Employer")
    for m in (9, 10, 11):
        await _txn(db, stranger.id, s_bank.id, dt.date(2026, m, 25), "5000.00", "Secret Salary")
    body = await auth_client.get(URL)
    assert "Secret" not in body.text and "7777" not in body.text
    assert body.json()["accounts"] == []


async def test_needs_a_session_and_is_rate_limited(client, auth_client):
    from app.core.ratelimit import limiter

    # session only
    anon = await client.get(URL)
    assert anon.status_code == 401
    limiter.enabled = True
    limiter.reset()
    codes = [(await auth_client.get(URL)).status_code for _ in range(32)]
    assert codes[:30] == [200] * 30 and codes[30:] == [429, 429]


async def test_the_event_list_and_the_projected_balance_agree(auth_client, db):
    """Every subscription and income occurrence that moves the balance is also in the event list, and
    the list adds up to the balance change (no budgets, so no everyday spending is taken off)."""
    uid = auth_client.user.id
    await _world(db, uid)
    body = (await auth_client.get(f"{URL}?days=60")).json()
    events = body["events"]
    assert {e["kind"] for e in events} == {"subscription", "income"}
    assert [e["date"] for e in events if e["kind"] == "income"] == ["2026-12-25", "2027-01-25"]
    assert len([e for e in events if e["kind"] == "subscription"]) == 2  # 3 Jan and 3 Feb
    series = body["total"]["series"]
    listed = sum(Decimal(str(e["amount"])) for e in events if e["date"] <= body["dates"][60])
    # no budgets: the series also falls by the trailing everyday average, which is zero here
    assert Decimal(str(series[60])) - Decimal(str(series[0])) == listed
