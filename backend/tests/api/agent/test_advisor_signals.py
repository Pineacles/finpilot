"""Money signals: each rule fires on its own data, stays absent without it, and never mixes users. Synthetic data only."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from app.core.clock import today
from app.models.planning import Budget, RecurringExpense
from app.services.agent import signals as signals_service
from tests.api.agent import helpers

URL = "/api/agent/signals"
D = dt.timedelta


async def get(client) -> list[dict]:
    res = await client.get(URL)
    assert res.status_code == 200, res.text
    return res.json()["signals"]


def of_kind(items, kind) -> list[dict]:
    return [s for s in items if s["kind"] == kind]


async def budget(db, uid, category_id, amount="100") -> Budget:
    row = Budget(
        user_id=uid,
        name="Food cap",
        amount=Decimal(amount),
        category_id=category_id,
        period="monthly",
        currency="CHF",
        start_date=dt.date(2026, 1, 1),
    )
    db.add(row)
    await db.flush()
    return row


async def tracked(db, uid, name="Streamy", amount="12.90", due=None, active=True) -> RecurringExpense:
    row = RecurringExpense(
        user_id=uid,
        name=name,
        amount=Decimal(amount),
        currency="CHF",
        frequency="monthly",
        next_due_date=due or today() + D(days=20),
        active=active,
    )
    db.add(row)
    await db.flush()
    return row


async def test_nothing_to_say_is_an_empty_list_and_scopes(db, agent_client):
    client = await agent_client("read")
    assert await get(client) == []
    assert (await client.get(URL)).json()["as_of"] == str(today())
    assert (await (await agent_client("write")).get(URL)).status_code == 200


async def test_budget_near_limit_then_exceeded_with_stable_keys(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    food = await helpers.category(db, uid, "Food")
    cap = await budget(db, uid, food.id)
    await helpers.txn(db, uid, acct, "-50", category_id=food.id, date=today())
    assert await get(client) == []  # 50 % is below the line
    spend = await helpers.txn(db, uid, acct, "-35", category_id=food.id, date=today())
    (near,) = of_kind(await get(client), "budget_near_limit")
    assert near["severity"] == "warning" and near["ids"] == {"budget_id": cap.id}
    assert "85 %" in near["message"] and "left in the period" in near["message"]
    assert (await get(client))[0]["key"] == near["key"]  # the same fact has the same key
    spend.amount = Decimal("-70")
    await db.flush()
    (over,) = of_kind(await get(client), "budget_exceeded")
    assert over["severity"] == "alert" and over["key"] != near["key"]
    assert of_kind(await get(client), "budget_near_limit") == []


async def test_price_change_needs_an_active_tracked_payment_and_a_real_difference(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    rec = await tracked(db, uid, "Streamy", "12.90")
    await helpers.txn(db, uid, acct, "-12.90", merchant="Streamy", date=today() - D(days=3))
    assert await get(client) == []
    paid = await helpers.txn(db, uid, acct, "-15.90", merchant="streamy", date=today() - D(days=1))
    (change,) = of_kind(await get(client), "price_change")
    assert change["severity"] == "warning" and change["ids"] == {
        "recurring_id": rec.id,
        "transaction_id": paid.id,
    }
    assert "15.90 CHF" in change["message"] and "12.90 CHF" in change["message"]
    assert "price_change:" + rec.id + ":15.90" == change["key"]
    rec.active = False
    await db.flush()
    assert of_kind(await get(client), "price_change") == []
    rec.active = True
    paid.date = today() - D(days=90)  # an old payment is not news
    await db.flush()
    assert of_kind(await get(client), "price_change") == []


async def test_new_subscription_only_while_running_and_not_tracked(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    for i in range(4):
        await helpers.txn(db, uid, acct, "-12.90", merchant="Streamy", date=today() - D(days=10 + 30 * i))
        await helpers.txn(db, uid, acct, "-9.90", merchant="Old Club", date=today() - D(days=400 + 30 * i))
    (new,) = of_kind(await get(client), "new_subscription")
    assert new["key"] == "new_subscription:streamy" and new["severity"] == "info"
    assert new["ids"] == {"detected_merchant": "Streamy"} and "not tracked" in new["message"]
    await tracked(db, uid, "Streamy")
    assert of_kind(await get(client), "new_subscription") == []


async def test_large_payment_uses_the_monthly_reviews_rule_and_the_last_14_days(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    shop = await helpers.category(db, uid, "Shopping")
    for i in range(6):
        await helpers.txn(
            db, uid, acct, "-20", merchant=f"Small {i}", date=today() - D(days=60 + i), category_id=shop.id
        )
    recent = await helpers.txn(
        db, uid, acct, "-90", merchant="Big Store", date=today() - D(days=3), category_id=shop.id
    )
    old = await helpers.txn(
        db, uid, acct, "-95", merchant="Big Store", date=today() - D(days=30), category_id=shop.id
    )
    found = of_kind(await get(client), "large_payment")
    assert [s["ids"] for s in found] == [{"transaction_id": recent.id}]
    assert found[0]["key"] == f"large_payment:{recent.id}" and "Shopping" in found[0]["message"]
    assert old.id not in str(found)


async def test_income_missing_when_the_usual_salary_is_late(db, agent_client, monkeypatch):
    fixed = dt.date(2026, 11, 20)
    monkeypatch.setattr(signals_service, "user_today", _const(fixed))
    client = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    salary = await helpers.category(db, uid, "Salary", "income")
    for month in (6, 7, 8, 9, 10):
        await helpers.txn(
            db, uid, acct, "5000", merchant="Employer", date=dt.date(2026, month, 5), category_id=salary.id
        )
    (missing,) = of_kind(await get(client), "income_missing")
    assert missing["key"] == "income_missing:2026-11" and missing["severity"] == "warning"
    assert "day 5" in missing["message"] and missing["ids"] == {}
    await helpers.txn(
        db, uid, acct, "5000", merchant="Employer", date=dt.date(2026, 11, 6), category_id=salary.id
    )
    assert of_kind(await get(client), "income_missing") == []


async def test_income_missing_needs_history_and_waits_for_the_grace_days(db, agent_client, monkeypatch):
    client = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    salary = await helpers.category(db, uid, "Salary", "income")
    monkeypatch.setattr(signals_service, "user_today", _const(dt.date(2026, 11, 20)))
    for month in (9, 10):
        await helpers.txn(db, uid, acct, "5000", date=dt.date(2026, month, 5), category_id=salary.id)
    assert of_kind(await get(client), "income_missing") == []  # two months are not a pattern
    await helpers.txn(db, uid, acct, "5000", date=dt.date(2026, 8, 5), category_id=salary.id)
    monkeypatch.setattr(signals_service, "user_today", _const(dt.date(2026, 11, 8)))
    assert of_kind(await get(client), "income_missing") == []  # day 8 is within 5 + 3
    monkeypatch.setattr(signals_service, "user_today", _const(dt.date(2026, 11, 9)))
    assert len(of_kind(await get(client), "income_missing")) == 1


async def test_low_balance_before_known_bills(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    await helpers.account(db, uid, opening_balance=Decimal("150"))
    assert of_kind(await get(client), "low_balance") == []  # no bill, nothing to project
    far = await tracked(db, uid, "Far", "500", due=today() + D(days=30))
    assert of_kind(await get(client), "low_balance") == []  # outside the 10 days
    small = await tracked(db, uid, "Small", "60", due=today() + D(days=4))
    (low,) = of_kind(await get(client), "low_balance")
    assert (
        low["severity"] == "warning"
        and "90.00 CHF" in low["message"]
        and low["ids"] == {"recurring_id": [small.id]}
    )
    rent = await tracked(db, uid, "Rent", "400", due=today() + D(days=2))
    (alert,) = of_kind(await get(client), "low_balance")
    assert alert["severity"] == "alert" and "-310.00 CHF" in alert["message"]
    assert (
        set(alert["ids"]["recurring_id"]) == {small.id, rent.id}
        and far.id not in alert["ids"]["recurring_id"]
    )
    assert alert["key"] != low["key"]
    rent.active = small.active = False
    await db.flush()
    assert of_kind(await get(client), "low_balance") == []


async def test_alerts_come_first_and_other_users_data_never_shows(db, agent_client):
    other = await agent_client("read")
    ouid = other.user.id
    await helpers.account(db, ouid, opening_balance=Decimal("1"))
    await tracked(db, ouid, "Rent", "400", due=today() + D(days=1))
    client = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid, opening_balance=Decimal("150"))
    food = await helpers.category(db, uid, "Food")
    await budget(db, uid, food.id)
    await helpers.txn(db, uid, acct, "-85", category_id=food.id, date=today())
    await tracked(db, uid, "Small", "60", due=today() + D(days=4))
    items = await get(client)
    assert [s["severity"] for s in items] == [
        "warning",
        "warning",
    ]  # 15 left after the budget spend and 60 bill
    assert {s["kind"] for s in items} == {"budget_near_limit", "low_balance"}
    assert await get(other) != items
    levels = {"alert": 0, "warning": 1, "info": 2}
    assert [levels[s["severity"]] for s in items] == sorted(levels[s["severity"]] for s in items)


def _const(day):
    async def fake(db, user_id):
        return day

    return fake
