"""The month tile: payday rules, fixed items still due, and safe to spend."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.models.ledger import Transaction
from app.models.planning import RecurringExpense
from app.services import month_summary
from tests.ingest.helpers import make_account

TODAY = dt.date(2026, 11, 12)  # a Thursday


def d(value: object) -> Decimal:
    return Decimal(str(value))


@pytest.mark.parametrize(
    ("year", "month", "day", "expected"),
    [
        (2026, 11, 25, dt.date(2026, 11, 25)),  # Wednesday
        (2026, 11, 14, dt.date(2026, 11, 13)),  # Saturday -> Friday
        (2026, 11, 15, dt.date(2026, 11, 13)),  # Sunday -> Friday
        (2026, 2, 31, dt.date(2026, 2, 27)),  # clamps to Feb 28 (a Saturday) -> Friday
        (2026, 11, 1, dt.date(2026, 10, 30)),  # Sunday the 1st -> Friday of the month before
        (2024, 2, 31, dt.date(2024, 2, 29)),  # leap year, Thursday
    ],
)
def test_effective_payday(year, month, day, expected):
    assert month_summary.effective_payday(year, month, day) == expected


def test_next_payday_this_month_or_next():
    assert month_summary.next_payday(dt.date(2026, 11, 12), 25) == dt.date(2026, 11, 25)
    assert month_summary.next_payday(dt.date(2026, 11, 25), 25) == dt.date(2026, 11, 25)  # today counts
    assert month_summary.next_payday(dt.date(2026, 11, 26), 25) == dt.date(2026, 12, 25)
    assert month_summary.next_payday(dt.date(2026, 12, 28), 25) == dt.date(2027, 1, 25)
    # the 14th is a Saturday in Nov 2026 (paid Friday the 13th): on the 14th the next one is December
    assert month_summary.next_payday(dt.date(2026, 11, 14), 14) == dt.date(2026, 12, 14)


def test_occurrences():
    first = dt.date(2026, 10, 20)
    assert month_summary.occurrences(first, "monthly", TODAY, dt.date(2026, 11, 25)) == [
        dt.date(2026, 11, 20)
    ]
    assert month_summary.occurrences(first, "monthly", TODAY, dt.date(2026, 11, 20)) == []  # end excluded
    assert month_summary.occurrences(dt.date(2026, 11, 22), "monthly", TODAY, dt.date(2026, 11, 25)) == [
        dt.date(2026, 11, 22)
    ]  # not yet due once: still ahead
    weekly = month_summary.occurrences(dt.date(2026, 10, 1), "weekly", TODAY, dt.date(2026, 11, 27))
    assert weekly == [dt.date(2026, 11, 12), dt.date(2026, 11, 19), dt.date(2026, 11, 26)]
    assert month_summary.occurrences(
        dt.date(2026, 1, 31), "monthly", dt.date(2026, 2, 1), dt.date(2026, 4, 1)
    ) == [
        dt.date(2026, 2, 28),
        dt.date(2026, 3, 31),
    ]
    assert month_summary.occurrences(dt.date(2026, 2, 20), "quarterly", TODAY, dt.date(2027, 1, 1)) == [
        dt.date(2026, 11, 20)
    ]


async def _txn(db, user_id, account_id, day, amount, *, status="booked", kind="regular", **kw):
    row = Transaction(
        user_id=user_id,
        account_id=account_id,
        status=status,
        kind=kind,
        date=day,
        amount=Decimal(amount),
        currency="CHF",
        merchant=kw.pop("merchant", "Shop"),
        source=kw.pop("source", "manual"),
        **kw,
    )
    db.add(row)
    await db.flush()
    return row


@pytest.fixture
def today(monkeypatch):
    async def fake(db, user_id):
        return TODAY

    monkeypatch.setattr(month_summary, "user_today", fake)


async def test_settings_validation(auth_client):
    async def put(**values):
        return await auth_client.put("/api/settings", json={"settings": values})

    for bad in ("0", "32", "abc", "1.5", "-3"):
        assert (await put(payday=bad)).status_code == 400, bad
    for bad in ("-1", "abc", "10.123", "NaN", "Infinity", "10000000000"):
        assert (await put(monthly_spending_plan=bad)).status_code == 400, bad

    ok = await put(payday="25", monthly_spending_plan="3200.50")
    assert ok.status_code == 200 and sorted(ok.json()["updated"]) == ["monthly_spending_plan", "payday"]
    got = (await auth_client.get("/api/settings")).json()
    assert got["settings"]["payday"] == "25" and got["settings"]["monthly_spending_plan"] == "3200.50"
    assert got["groups"]["planning"]["keys"] == ["payday", "monthly_spending_plan"]

    assert (await put(payday="", monthly_spending_plan="")).status_code == 200  # empty clears
    assert (await auth_client.delete("/api/settings/payday")).status_code == 200


async def test_month_summary_unset_returns_nulls(db, auth_client, today):
    bank = await make_account(db, auth_client.user.id)
    await _txn(db, auth_client.user.id, bank.id, dt.date(2026, 11, 3), "-80")
    body = (await auth_client.get("/api/dashboard/month-summary")).json()
    assert body["month"] == "2026-11" and body["as_of"] == "2026-11-12"
    assert d(body["spent"]["total"]) == 80 and d(body["spent"]["pending"]) == 0
    assert body["monthly_plan"] is None and body["payday"] is None and body["next_payday"] is None
    assert body["days_to_payday"] is None and body["still_due"] is None and body["safe_to_spend"] is None
    assert body["needs_setup"] == ["payday", "monthly_spending_plan"]
    assert body["cards"] == []


async def test_month_summary_safe_to_spend(db, auth_client, today):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    card = await make_account(
        db, uid, name="Card", kind="card", iban=None, institution="viseca", settlement_account_id=bank.id
    )
    await _txn(db, uid, bank.id, dt.date(2026, 11, 3), "-100")  # booked spending
    await _txn(db, uid, card.id, dt.date(2026, 11, 5), "-40", status="pending")  # pending card purchase
    await _txn(db, uid, card.id, dt.date(2026, 11, 6), "10")  # refund on the card: reduces spending
    await _txn(db, uid, bank.id, dt.date(2026, 11, 7), "-500", kind="settlement")  # card bill: not spending
    await _txn(db, uid, bank.id, dt.date(2026, 11, 8), "-300", kind="transfer")  # own account: not spending
    await _txn(db, uid, bank.id, dt.date(2026, 11, 9), "3000")  # income: not spending
    await _txn(
        db, uid, bank.id, dt.date(2026, 10, 30), "-999"
    )  # last month, but inside the pay period that began Fri Oct 23
    await _txn(db, uid, bank.id, dt.date(2026, 11, 10), "-7", status="void")  # expired: counts nowhere
    db.add_all(
        [
            RecurringExpense(  # stale date, monthly: next occurrence is Nov 20, before payday
                user_id=uid,
                name="Gym",
                amount=Decimal("120"),
                frequency="monthly",
                next_due_date=dt.date(2026, 10, 20),
            ),
            RecurringExpense(  # due after payday: not counted
                user_id=uid,
                name="Rent",
                amount=Decimal("1500"),
                frequency="monthly",
                next_due_date=dt.date(2026, 11, 28),
            ),
            RecurringExpense(  # inactive
                user_id=uid,
                name="Old",
                amount=Decimal("50"),
                frequency="monthly",
                next_due_date=dt.date(2026, 11, 15),
                active=False,
            ),
            RecurringExpense(  # weekly: Nov 12, 19 are before payday the 25th (the 26th is not)
                user_id=uid,
                name="Paper",
                amount=Decimal("5"),
                frequency="weekly",
                next_due_date=dt.date(2026, 11, 5),
            ),
        ]
    )
    await db.flush()
    assert (
        await auth_client.put(
            "/api/settings", json={"settings": {"payday": "25", "monthly_spending_plan": "2000"}}
        )
    ).status_code == 200

    body = (await auth_client.get("/api/dashboard/month-summary")).json()
    assert d(body["spent"]["total"]) == 130  # 100 + 40 - 10
    assert d(body["spent"]["pending"]) == 40 and d(body["spent"]["booked"]) == 90
    assert body["payday"] == 25 and body["next_payday"] == "2026-11-25" and body["days_to_payday"] == 13
    due = body["still_due"]
    assert [(i["name"], i["due_date"]) for i in due["items"]] == [
        ("Paper", "2026-11-12"),
        ("Paper", "2026-11-19"),
        ("Gym", "2026-11-20"),
    ]
    assert d(due["total"]) == 130
    assert d(body["monthly_plan"]) == 2000
    assert body["period_start"] == "2026-10-23" and d(body["spent_period"]["total"]) == 130 + 999
    assert d(body["safe_to_spend"]) == 2000 - (130 + 999) - 130 and body["needs_setup"] == []

    [bill] = body["cards"]  # owed: purchases minus payments, reusing the card logic
    assert bill["account_id"] == card.id and d(bill["owed"]) == 30 and d(bill["owed_pending"]) == 40


async def test_month_summary_only_payday_or_only_plan(db, auth_client, today):
    await auth_client.put("/api/settings", json={"settings": {"monthly_spending_plan": "1000"}})
    body = (await auth_client.get("/api/dashboard/month-summary")).json()
    assert d(body["monthly_plan"]) == 1000 and body["safe_to_spend"] is None
    assert body["needs_setup"] == ["payday"]

    await auth_client.put("/api/settings", json={"settings": {"monthly_spending_plan": "", "payday": "31"}})
    body = (await auth_client.get("/api/dashboard/month-summary")).json()
    assert body["next_payday"] == "2026-11-30" and body["days_to_payday"] == 18  # 30th is a Monday
    assert body["still_due"]["items"] == [] and body["safe_to_spend"] is None
    assert body["needs_setup"] == ["monthly_spending_plan"]


async def test_month_summary_is_per_user_and_needs_login(db, auth_client, client, user, today):
    other = await user(email="other@example.com")
    acct = await make_account(db, other.id, name="Theirs")
    await _txn(db, other.id, acct.id, dt.date(2026, 11, 2), "-999")
    body = (await auth_client.get("/api/dashboard/month-summary")).json()
    assert d(body["spent"]["total"]) == 0
    assert (await client.get("/api/dashboard/month-summary")).status_code == 401
