"""A fair pace: this month so far against the same day of earlier months."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.models.categorization import Category
from app.models.ledger import Transaction
from app.services import month_pace
from tests.ingest.helpers import make_account

TODAY = dt.date(2026, 12, 9)


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    async def fake(db, user_id):
        return TODAY

    monkeypatch.setattr(month_pace, "user_today", fake)


async def _spend(db, uid, account, day, amount, *, category=None):
    db.add(
        Transaction(
            user_id=uid, account_id=account.id, status="booked", kind="regular", date=day,
            booking_date=day, amount=Decimal(f"-{amount}"), currency="CHF", merchant="Shop",
            source="manual", category_id=category.id if category else None,
        )
    )  # fmt: skip
    await db.flush()


async def test_fixed_costs_early_make_a_straight_line_wrong_but_the_comparison_fair(auth_client, db):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    # Rent of 1800 lands on the 1st of every month; everything else is small and spread out.
    for month in (9, 10, 11, 12):
        await _spend(db, uid, bank, dt.date(2026, month, 1), 1800)
    await _spend(db, uid, bank, dt.date(2026, 11, 5), 100)  # before the 9th: in the 9-day figure
    await _spend(db, uid, bank, dt.date(2026, 11, 20), 500)  # after the 9th: not in it
    await _spend(db, uid, bank, dt.date(2026, 10, 8), 200)
    await _spend(db, uid, bank, dt.date(2026, 9, 25), 300)  # after the 9th
    await _spend(db, uid, bank, dt.date(2026, 12, 4), 250)
    await db.commit()
    body = (await auth_client.get("/api/dashboard/stats/month-pace")).json()
    assert body["month"] == "2026-12" and body["day"] == 9
    assert float(body["spent"]) == 2050.0
    assert body["previous"]["month"] == "2026-11" and float(body["previous"]["spent"]) == 1900.0
    assert float(body["vs_previous"]) == 150.0
    # by the 9th: Nov 1900, Oct 2000, Sep 1800 -> usual 1900
    assert body["usual_months"] == 3 and float(body["usual"]) == 1900.0
    assert float(body["vs_usual"]) == 150.0


async def test_new_user_has_no_usual_and_leaves_out_empty_months(auth_client, db):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    await _spend(db, uid, bank, dt.date(2026, 12, 2), 80)
    await db.commit()
    body = (await auth_client.get("/api/dashboard/stats/month-pace")).json()
    assert float(body["spent"]) == 80.0
    assert (
        body["previous"] is None
        and body["usual"] is None
        and body["vs_usual"] is None
        and body["vs_previous"] is None
    )
    assert body["usual_months"] == 0


async def test_only_one_earlier_month_is_the_usual_and_the_spending_rule_applies(auth_client, db):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    income = Category(user_id=uid, name="Salary back", type="income", color_index=1)
    db.add(income)
    await db.flush()
    await _spend(db, uid, bank, dt.date(2026, 11, 3), 400)
    await _spend(db, uid, bank, dt.date(2026, 11, 4), 999, category=income)  # not spending
    await _spend(db, uid, bank, dt.date(2026, 12, 3), 450)
    await db.commit()
    body = (await auth_client.get("/api/dashboard/stats/month-pace")).json()
    assert body["usual_months"] == 1 and float(body["usual"]) == 400.0
    assert float(body["vs_usual"]) == 50.0


async def test_a_short_month_is_counted_to_its_last_day(db):
    # The 31st of a month against February: the whole of February is compared, not an empty day 31.
    assert month_pace._through_day(dt.date(2026, 2, 1), 31) == dt.date(2026, 2, 28)
    assert month_pace._through_day(dt.date(2026, 12, 1), 9) == dt.date(2026, 12, 9)


async def test_daily_series_is_a_running_total_for_this_month_and_all_of_last(auth_client, db):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    await _spend(db, uid, bank, dt.date(2026, 12, 2), 40)
    await _spend(db, uid, bank, dt.date(2026, 12, 2), 10)
    await _spend(db, uid, bank, dt.date(2026, 12, 7), 25)
    await _spend(db, uid, bank, dt.date(2026, 12, 20), 999)  # after today: not a real day yet
    await _spend(db, uid, bank, dt.date(2026, 11, 30), 70)
    await db.commit()
    body = (await auth_client.get("/api/dashboard/stats/daily")).json()
    cur, prev = body["current"], body["previous"]
    assert cur["month"] == "2026-12" and len(cur["points"]) == 9  # stops at today, the 9th
    assert [float(p["total"]) for p in cur["points"]] == [0, 50, 50, 50, 50, 50, 75, 75, 75]
    assert float(cur["points"][1]["spent"]) == 50
    assert prev["month"] == "2026-11" and len(prev["points"]) == 30  # the whole month
    assert float(prev["points"][-1]["total"]) == 70 and float(prev["points"][0]["total"]) == 0


async def test_overview_recent_uses_the_list_order_date_then_id_descending(auth_client, db):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    for _ in range(4):
        await _spend(db, uid, bank, dt.date(2026, 12, 3), 10)
    await _spend(db, uid, bank, dt.date(2026, 12, 8), 10)
    await db.commit()
    recent = (await auth_client.get("/api/dashboard/overview")).json()["recent_transactions"]
    listed = (await auth_client.get("/api/dashboard/transactions", params={"limit": 5})).json()
    assert [r["id"] for r in recent] == [r["id"] for r in listed]
    same_day = [r["id"] for r in recent if r["date"] == "2026-12-03"]
    assert same_day == sorted(same_day, reverse=True)


async def test_a_save_that_repeats_the_stored_note_does_not_stamp_its_source(auth_client, db):
    from sqlalchemy import select

    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    await _spend(db, uid, bank, dt.date(2026, 12, 3), 10)
    await db.commit()
    row = (await db.execute(select(Transaction).where(Transaction.user_id == uid))).scalar_one()
    tid = row.id
    url = f"/api/dashboard/transactions/{tid}"
    # empty string against no note: not an edit
    assert (await auth_client.patch(url, json={"notes": ""})).status_code == 200
    await db.refresh(row)
    assert row.notes_source is None and not row.notes
    # a real note is stamped
    assert (await auth_client.patch(url, json={"notes": "shared with Lena"})).status_code == 200
    await db.refresh(row)
    assert row.notes == "shared with Lena" and row.notes_source == "user"
    # the same note again leaves the source alone
    row.notes_source = "agent"
    await db.commit()
    assert (await auth_client.patch(url, json={"notes": "shared with Lena"})).status_code == 200
    await db.refresh(row)
    assert row.notes_source == "agent"
    # an emptied note is no note: null, and nobody named as its writer
    assert (await auth_client.patch(url, json={"notes": ""})).status_code == 200
    await db.refresh(row)
    assert row.notes is None and row.notes_source is None
