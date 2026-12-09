"""Weekly recap: last full week against the week before and the budget, categories, unusual payments, bills.

Invented merchants and amounts only. Today is fixed at Wednesday 2026-12-09, so the recap week is
Monday 2026-11-30 to Sunday 2026-12-06 and the week before is 2026-11-23 to 2026-11-29."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.models.categorization import Category
from app.models.ledger import Transaction
from app.models.planning import Budget
from app.services import cashflow_forecast, review_reports, subscriptions, user_time, weekly_recap
from tests.ingest.helpers import make_account

TODAY = dt.date(2026, 12, 9)
URL = "/api/dashboard/weekly-recap"


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    async def fake(db, user_id):
        return TODAY

    for mod in (weekly_recap, cashflow_forecast, subscriptions, user_time):
        monkeypatch.setattr(mod, "user_today", fake)


async def _txn(db, uid, account_id, day, amount, merchant, category_id=None, **kw):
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
            **kw,
        )
    )
    await db.flush()


async def _cats(db, uid):
    food = Category(user_id=uid, name="Food", type="expense")
    fun = Category(user_id=uid, name="Fun", type="expense")
    db.add_all([food, fun])
    await db.flush()
    return food, fun


def test_the_recap_week_is_the_last_full_monday_to_sunday() -> None:
    assert weekly_recap.last_full_week(dt.date(2026, 12, 9)) == (dt.date(2026, 11, 30), dt.date(2026, 12, 6))
    assert weekly_recap.last_full_week(dt.date(2026, 12, 7)) == (
        dt.date(2026, 11, 30),
        dt.date(2026, 12, 6),
    )  # Monday
    assert weekly_recap.last_full_week(dt.date(2026, 12, 6)) == (
        dt.date(2026, 11, 23),
        dt.date(2026, 11, 29),
    )  # Sunday


async def test_spend_change_top_categories_and_budget(auth_client, db):
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    food, fun = await _cats(db, uid)
    await _txn(db, uid, bank.id, dt.date(2026, 12, 1), "-60.00", "Corner Grocer", food.id)
    await _txn(db, uid, bank.id, dt.date(2026, 12, 5), "-40.00", "Cinema Hall", fun.id)
    await _txn(db, uid, bank.id, dt.date(2026, 11, 25), "-50.00", "Corner Grocer", food.id)
    await _txn(
        db, uid, bank.id, dt.date(2026, 12, 8), "-999.00", "Too Recent", food.id
    )  # this week: not in the recap
    await _txn(
        db, uid, bank.id, dt.date(2026, 12, 2), "-200.00", "Own Savings", kind="transfer"
    )  # not spending
    await _txn(db, uid, bank.id, dt.date(2026, 12, 3), "3000.00", "Employer AG")  # income is not spending
    db.add(
        Budget(
            user_id=uid,
            name="Month",
            amount=Decimal("520.00"),
            currency="CHF",
            period="monthly",
            start_date=dt.date(2026, 1, 1),
        )
    )
    await db.flush()

    body = (await auth_client.get(URL)).json()
    assert (body["week_start"], body["week_end"]) == ("2026-11-30", "2026-12-06")
    assert body["spent"] == 100.0 and body["previous_spent"] == 50.0
    assert body["change"] == 50.0 and body["change_pct"] == 100.0
    assert [(c["name"], c["spent"], c["previous"], c["change"]) for c in body["top_categories"]] == [
        ("Food", 60.0, 50.0, 10.0),
        ("Fun", 40.0, 0.0, 40.0),
    ]
    # 520 a month is 120 a week (520 * 12 / 52)
    assert body["budget"] == {"weekly_share": 120.0, "used_pct": 83.3, "over": False}
    assert body["empty"] is False and body["currency"] == "CHF"


async def test_over_budget_and_no_budget(auth_client, db):
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    await _txn(db, uid, bank.id, dt.date(2026, 12, 2), "-150.00", "Hardware Hall")
    assert (await auth_client.get(URL)).json()["budget"] is None
    db.add(
        Budget(
            user_id=uid,
            name="Month",
            amount=Decimal("260.00"),
            currency="CHF",
            period="monthly",
            start_date=dt.date(2026, 1, 1),
        )
    )
    await db.flush()
    budget = (await auth_client.get(URL)).json()["budget"]
    assert budget["weekly_share"] == 60.0 and budget["over"] is True and budget["used_pct"] == 250.0


async def test_unusual_payments_and_uncategorised_rows(auth_client, db):
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    food, _ = await _cats(db, uid)
    for week in range(1, 6):  # a habit of small food payments
        await _txn(
            db,
            uid,
            bank.id,
            dt.date(2026, 11, 1) + dt.timedelta(days=week),
            "-20.00",
            "Corner Grocer",
            food.id,
        )
    await _txn(db, uid, bank.id, dt.date(2026, 12, 3), "-400.00", "Corner Grocer", food.id)
    await _txn(db, uid, bank.id, dt.date(2026, 12, 4), "-12.00", "Mystery Shop")
    body = (await auth_client.get(URL)).json()
    assert [(u["merchant"], u["reason"], u["amount"]) for u in body["unusual"]] == [
        ("Corner Grocer", "large_for_category", -400.0)
    ]
    assert {c["name"] for c in body["top_categories"]} == {"Food", "Uncategorised"}


async def test_what_is_due_in_the_next_seven_days(auth_client, db):
    from app.models.planning import RecurringExpense

    uid = auth_client.user.id
    bank = await make_account(db, uid)
    for m in (9, 10, 11):  # a subscription due on the 12th
        await _txn(db, uid, bank.id, dt.date(2026, m, 12), "-13.90", "Streamly")
    db.add(
        RecurringExpense(
            user_id=uid,
            name="Gym Club",
            amount=Decimal("39.00"),
            currency="CHF",
            frequency="monthly",
            next_due_date=dt.date(2026, 12, 15),
        )
    )
    db.add(
        RecurringExpense(
            user_id=uid,
            name="Far Away",
            amount=Decimal("5.00"),
            currency="CHF",
            frequency="monthly",
            next_due_date=dt.date(2026, 12, 28),
        )
    )
    await db.flush()
    from tests.services.test_qr_bill import payload

    await auth_client.post("/api/dashboard/qr-bills", json={"payload": payload(), "due_date": "2026-12-14"})
    body = (await auth_client.get(URL)).json()
    got = [(u["date"], u["label"], u["kind"]) for u in body["upcoming"]]
    assert got == [
        ("2026-12-12", "Streamly", "subscription"),
        ("2026-12-14", "Muster Garten AG", "bill"),
        ("2026-12-15", "Gym Club", "recurring"),
    ]
    assert body["upcoming_days"] == 7


async def test_empty_ledger(auth_client):
    body = (await auth_client.get(URL)).json()
    assert body["empty"] is True and body["spent"] == 0 and body["change_pct"] is None
    assert body["top_categories"] == [] and body["unusual"] == [] and body["upcoming"] == []


async def test_user_never_sees_another_users_week(auth_client, user, db):
    stranger = await user()
    s_bank = await make_account(db, stranger.id, name="Stranger Bank")
    await _txn(db, stranger.id, s_bank.id, dt.date(2026, 12, 2), "-5555.55", "Secret Shop")
    body = await auth_client.get(URL)
    assert "Secret" not in body.text and "5555" not in body.text
    assert body.json()["empty"] is True


async def test_needs_a_session_and_is_rate_limited(client, auth_client):
    from app.core.ratelimit import limiter

    assert (await client.get(URL)).status_code == 401
    limiter.enabled = True
    limiter.reset()
    codes = [(await auth_client.get(URL)).status_code for _ in range(32)]
    assert codes[:30] == [200] * 30 and codes[30:] == [429, 429]


def test_review_reports_exposes_the_category_spend() -> None:
    assert callable(review_reports.spending_by_category)
