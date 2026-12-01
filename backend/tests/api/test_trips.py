"""Trips: detection, confirming, restoring, keeping them out of everyday spending."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.models.ledger import Transaction
from app.services import stats_trend, trips
from tests.ingest.helpers import make_account

TODAY = dt.date(2026, 11, 12)


def d(value: object) -> Decimal:
    return Decimal(str(value))


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    async def fake(db, user_id):
        return TODAY

    monkeypatch.setattr(stats_trend, "user_today", fake)


async def _pay(db, uid, account_id, day, chf, *, cur="KRW", orig="10000", **kw):
    row = Transaction(
        user_id=uid,
        account_id=account_id,
        date=day,
        amount=Decimal(chf),
        currency="CHF",
        original_amount=Decimal(orig) if cur else None,
        original_currency=cur,
        merchant=kw.pop("merchant", "Shop"),
        source="manual",
        **kw,
    )
    db.add(row)
    await db.flush()
    return row


async def _korea(db, uid, account_id):
    days = [
        dt.date(2026, 5, 3),
        dt.date(2026, 5, 4),
        dt.date(2026, 5, 4),
        dt.date(2026, 5, 6),
        dt.date(2026, 5, 9),
        dt.date(2026, 5, 10),
    ]
    return [await _pay(db, uid, account_id, day, "-10") for day in days]


async def test_a_run_of_payments_is_a_candidate_but_scattered_ones_are_not(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    await _korea(db, uid, bank.id)
    for month in range(1, 9):  # online shop in USD, one a month: never a trip
        await _pay(db, uid, bank.id, dt.date(2026, month, 15), "-20", cur="USD", orig="22")
    for day in range(1, 4):  # too few payments in JPY
        await _pay(db, uid, bank.id, dt.date(2026, 3, day), "-5", cur="JPY", orig="900")
    await _pay(db, uid, bank.id, dt.date(2026, 5, 5), "-3", cur=None)  # CHF payment, not foreign
    got = (await auth_client.get("/api/dashboard/trips/candidates")).json()
    assert len(got) == 1
    c = got[0]
    assert (c["currency"], c["country"], c["start_date"], c["end_date"], c["count"]) == (
        "KRW",
        "Korea",
        "2026-05-03",
        "2026-05-10",
        6,
    )
    assert d(c["total"]) == 60 and c["suggested_name"] == "Korea, May 2026"


def test_cluster_splits_on_gaps_and_needs_five():
    day = dt.date(2026, 1, 1)
    items = [(day + dt.timedelta(days=i), Decimal(1), str(i)) for i in (0, 1, 2, 3, 4, 30, 31, 32)]
    runs = trips.cluster(items)
    assert [len(r) for r in runs] == [5]


async def test_confirming_sets_travel_and_keeps_it_out_of_everyday_spending(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    rows = await _korea(db, uid, bank.id)
    hotel = await _pay(db, uid, bank.id, dt.date(2026, 5, 1), "-300", cur=None, merchant="Hotel")
    await _pay(db, uid, bank.id, dt.date(2026, 5, 20), "-40", cur=None, merchant="Home")
    ids = [r.id for r in rows] + [hotel.id]

    pre = (
        await auth_client.get(
            "/api/dashboard/trips/preview",
            params={"start": "2026-05-01", "end": "2026-05-12", "currency": "KRW"},
        )
    ).json()
    assert len(pre) == 7 and sum(1 for p in pre if p["core"]) == 6  # the hotel is offered, not core

    trip = (
        await auth_client.post(
            "/api/dashboard/trips",
            json={
                "name": "Korea, May 2026",
                "start_date": "2026-05-01",
                "end_date": "2026-05-12",
                "transaction_ids": ids,
            },
        )
    ).json()
    assert trip["count"] == 7 and d(trip["total"]) == 360 and trip["days"] == 12 and d(trip["per_day"]) == 30
    assert trip["top_categories"][0]["name"] == "Uncategorised"
    for r in [*rows, hotel]:
        await db.refresh(r)
        assert (r.category_source, r.trip_id) == ("trip", trip["id"])
    assert (await auth_client.get("/api/dashboard/trips/candidates")).json() == []

    spending = (await auth_client.get("/api/dashboard/stats/spending-by-month", params={"months": 8})).json()
    may = next(m for m in spending["months"] if m["month"] == "2026-05")
    assert d(may["total"]) == 40  # only the home purchase: the trip is out of everyday spending

    await auth_client.patch(f"/api/dashboard/trips/{trip['id']}", json={"count_in_averages": True})
    spending = (await auth_client.get("/api/dashboard/stats/spending-by-month", params={"months": 8})).json()
    assert d(next(m for m in spending["months"] if m["month"] == "2026-05")["total"]) == 400


async def test_removing_a_trip_restores_categories_but_not_hand_changes(db, auth_client):
    from app.models.categorization import Category

    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    food = Category(user_id=uid, name="Food", type="expense", color_index=1)
    db.add(food)
    await db.flush()
    a = await _pay(
        db, uid, bank.id, dt.date(2026, 5, 3), "-10", category_id=food.id, category_source="merchant"
    )
    b = await _pay(
        db, uid, bank.id, dt.date(2026, 5, 4), "-10", category_id=food.id, category_source="merchant"
    )
    trip = (
        await auth_client.post(
            "/api/dashboard/trips",
            json={
                "name": "T",
                "start_date": "2026-05-03",
                "end_date": "2026-05-04",
                "transaction_ids": [a.id, b.id],
            },
        )
    ).json()
    assert [c["name"] for c in trip["top_categories"]] == ["Food"]  # the trip page keeps the real categories
    await db.refresh(b)
    b.category_id, b.category_source = None, "user"  # the owner chose by hand inside the trip
    await db.flush()

    resp = await auth_client.delete(f"/api/dashboard/trips/{trip['id']}")
    assert resp.json()["released"] == 2
    for r in (a, b):
        await db.refresh(r)
        assert r.trip_id is None
    assert (a.category_id, a.category_source) == (food.id, "merchant")
    assert (b.category_id, b.category_source) == (None, "user")


async def test_trips_are_private_and_validated(db, auth_client, user):
    other = await user(email="other-trip@example.com")
    bank = await make_account(db, other.id, name="Theirs")
    theirs = await _pay(db, other.id, bank.id, dt.date(2026, 5, 3), "-10")
    mine = (
        await auth_client.post(
            "/api/dashboard/trips",
            json={
                "name": "Mine",
                "start_date": "2026-05-01",
                "end_date": "2026-05-05",
                "transaction_ids": [theirs.id],
            },
        )
    ).json()
    assert mine["count"] == 0  # another user's row is never taken
    await db.refresh(theirs)
    assert theirs.trip_id is None

    from app.models.trips import Trip

    foreign = Trip(
        user_id=other.id, name="Theirs", start_date=dt.date(2026, 1, 1), end_date=dt.date(2026, 1, 2)
    )
    db.add(foreign)
    await db.flush()
    assert (await auth_client.get(f"/api/dashboard/trips/{foreign.id}")).status_code == 404
    assert (await auth_client.delete(f"/api/dashboard/trips/{foreign.id}")).status_code == 404
    assert (
        await auth_client.patch(f"/api/dashboard/trips/{foreign.id}", json={"name": "x"})
    ).status_code == 404
    assert [t["name"] for t in (await auth_client.get("/api/dashboard/trips")).json()] == ["Mine"]
    bad = await auth_client.post(
        "/api/dashboard/trips", json={"name": "x", "start_date": "2026-05-05", "end_date": "2026-05-01"}
    )
    assert bad.status_code == 400


async def test_a_semester_abroad_is_allowed_but_more_than_a_year_is_not(auth_client):
    semester = await auth_client.post(
        "/api/dashboard/trips",
        json={"name": "Semester", "start_date": "2025-02-24", "end_date": "2025-07-15"},
    )
    assert semester.status_code in (200, 201)
    too_long = await auth_client.post(
        "/api/dashboard/trips",
        json={"name": "Too long", "start_date": "2025-01-01", "end_date": "2026-01-03"},
    )
    assert too_long.status_code == 400
