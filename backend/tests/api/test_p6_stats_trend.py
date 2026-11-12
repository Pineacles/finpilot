"""Statistics page: spending per month by category, and net worth over time."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.models.categorization import Category
from app.models.ledger import Transaction
from app.models.portfolio import PortfolioSnapshot
from app.services import stats_trend
from tests.ingest.helpers import make_account

TODAY = dt.date(2026, 11, 12)


def d(value: object) -> Decimal:
    return Decimal(str(value))


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    async def fake(db, user_id):
        return TODAY

    monkeypatch.setattr(stats_trend, "user_today", fake)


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
        source="manual",
        **kw,
    )
    db.add(row)
    await db.flush()
    return row


async def _cat(db, user_id, name, hue, *, type="expense", parent_id=None):
    cat = Category(user_id=user_id, name=name, type=type, color_index=hue, parent_id=parent_id)
    db.add(cat)
    await db.flush()
    return cat


async def _spending_world(db, uid):
    bank = await make_account(db, uid, name="Bank")
    card = await make_account(db, uid, name="Card", kind="card", iban=None, settlement_account_id=bank.id)
    food = await _cat(db, uid, "Food", 2)
    groceries = await _cat(db, uid, "Groceries", 3, parent_id=food.id)
    dining = await _cat(db, uid, "Dining", 1)
    friends = await _cat(db, uid, "Friends", 4, type="transfer")
    rows = [
        (bank, dt.date(2026, 8, 20), "-999", {}),  # before the window
        (bank, dt.date(2026, 9, 5), "-50", {"category_id": groceries.id}),
        (bank, dt.date(2026, 10, 2), "-80", {"category_id": dining.id}),
        (bank, dt.date(2026, 10, 9), "-20", {"category_id": groceries.id}),
        (bank, dt.date(2026, 11, 3), "-30", {"category_id": groceries.id}),
        (card, dt.date(2026, 11, 5), "-15", {"category_id": groceries.id, "status": "pending"}),
        (card, dt.date(2026, 11, 6), "5", {"category_id": groceries.id}),  # refund: reduces spending
        (bank, dt.date(2026, 11, 7), "-10", {}),  # uncategorized
        (bank, dt.date(2026, 11, 8), "-500", {"kind": "settlement"}),  # card bill
        (bank, dt.date(2026, 11, 8), "-300", {"kind": "transfer"}),
        (bank, dt.date(2026, 11, 9), "-40", {"category_id": friends.id}),  # transfer category
        (bank, dt.date(2026, 11, 9), "2000", {}),  # income
        (bank, dt.date(2026, 11, 10), "-7", {"category_id": dining.id, "status": "void"}),
    ]
    for account, day, amount, kw in rows:
        await _txn(db, uid, account.id, day, amount, **kw)
    return food, groceries, dining


async def test_spending_by_month_by_category_with_running_month_and_pending(db, auth_client):
    food, groceries, dining = await _spending_world(db, auth_client.user.id)
    body = (await auth_client.get("/api/dashboard/stats/spending-by-month", params={"months": 3})).json()
    assert body["currency"] == "CHF" and body["level"] == "category"
    assert [(m["month"], m["running"]) for m in body["months"]] == [
        ("2026-09", False),
        ("2026-10", False),
        ("2026-11", True),
    ]
    sep, octo, nov = body["months"]
    assert d(sep["total"]) == 50 and [c["name"] for c in sep["categories"]] == ["Groceries"]
    assert [(c["name"], d(c["total"])) for c in octo["categories"]] == [("Dining", 80), ("Groceries", 20)]
    assert d(octo["total"]) == 100 and d(octo["pending"]) == 0

    # November: groceries 30 + 15 pending - 5 refund; uncategorized 10; no settlement, transfer or income
    cats = {c["name"]: c for c in nov["categories"]}
    assert d(cats["Groceries"]["total"]) == 40 and d(cats["Groceries"]["pending"]) == 15
    assert cats["Groceries"]["color_index"] == 3 and cats["Groceries"]["category_id"] == groceries.id
    assert d(cats["Uncategorized"]["total"]) == 10 and cats["Uncategorized"]["category_id"] is None
    assert set(cats) == {"Groceries", "Uncategorized"}
    assert d(nov["total"]) == 50 and d(nov["pending"]) == 15

    assert [(e["name"], d(e["total"])) for e in body["legend"]] == [
        ("Groceries", 110),
        ("Dining", 80),
        ("Uncategorized", 10),
    ]


async def test_spending_by_month_rolls_up_to_parent_and_fills_empty_months(db, auth_client):
    food, groceries, dining = await _spending_world(db, auth_client.user.id)
    body = (
        await auth_client.get(
            "/api/dashboard/stats/spending-by-month", params={"months": 4, "level": "parent"}
        )
    ).json()
    assert body["level"] == "parent" and body["months"][0]["month"] == "2026-08"
    aug = body["months"][0]
    assert d(aug["total"]) == 999 and aug["categories"][0]["name"] == "Uncategorized"  # inside the window
    nov = body["months"][-1]
    names = {c["name"]: c for c in nov["categories"]}
    assert d(names["Food"]["total"]) == 40 and names["Food"]["color_index"] == 2  # Groceries under Food
    assert "Groceries" not in names

    one = (await auth_client.get("/api/dashboard/stats/spending-by-month", params={"months": 1})).json()
    assert [m["month"] for m in one["months"]] == ["2026-11"]

    empty = (await auth_client.get("/api/dashboard/stats/spending-by-month", params={"months": 2})).json()
    assert [d(m["total"]) for m in empty["months"]] == [100, 50]


async def test_spending_by_month_is_empty_for_a_new_user_and_validates(auth_client, client):
    body = (await auth_client.get("/api/dashboard/stats/spending-by-month", params={"months": 2})).json()
    assert [m["total"] for m in body["months"]] == [0, 0] and body["legend"] == []
    for bad in ({"months": 0}, {"months": 61}, {"level": "x"}):
        assert (
            await auth_client.get("/api/dashboard/stats/spending-by-month", params=bad)
        ).status_code == 422
    assert (await client.get("/api/dashboard/stats/spending-by-month")).status_code == 401


async def test_spending_by_month_ignores_other_users(db, auth_client, user):
    other = await user(email="other@example.com")
    await _spending_world(db, other.id)
    body = (await auth_client.get("/api/dashboard/stats/spending-by-month")).json()
    assert body["legend"] == []


async def test_net_worth_from_snapshots_and_ledger(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank", opening_balance=Decimal("1000"))
    card = await make_account(db, uid, name="Card", kind="card", iban=None)
    await _txn(db, uid, bank.id, dt.date(2026, 10, 1), "-100")
    await _txn(db, uid, bank.id, dt.date(2026, 11, 5), "-50", status="pending")
    await _txn(db, uid, bank.id, dt.date(2026, 11, 6), "-9999", status="void")
    await _txn(db, uid, card.id, dt.date(2026, 11, 6), "-30")
    for day, value in (
        (dt.date(2026, 7, 1), "4000"),
        (dt.date(2026, 10, 15), "5000"),
        (dt.date(2026, 11, 1), "5200"),
    ):
        db.add(
            PortfolioSnapshot(
                user_id=uid,
                snapshot_date=day,
                total_value=Decimal(value),
                total_cost=Decimal(0),
                total_pnl=Decimal(0),
            )
        )
    db.add(  # a per-account snapshot is not the whole portfolio: never used
        PortfolioSnapshot(
            user_id=uid,
            account_id=bank.id,
            snapshot_date=dt.date(2026, 11, 2),
            total_value=Decimal(1),
            total_cost=Decimal(0),
            total_pnl=Decimal(0),
        )
    )
    await db.flush()

    body = (await auth_client.get("/api/dashboard/stats/net-worth", params={"days": 60})).json()
    assert body["currency"] == "CHF" and body["first_snapshot"] == "2026-07-01"
    points = {p["date"]: p for p in body["points"]}
    assert list(points) == ["2026-10-15", "2026-11-01", "2026-11-12"]  # snapshot dates in range, plus today
    oct15 = points["2026-10-15"]
    assert (d(oct15["portfolio"]), d(oct15["bank"]), d(oct15["card"])) == (5000, 900, 0)
    assert d(oct15["net_worth"]) == 5900
    assert d(points["2026-11-01"]["net_worth"]) == 6100
    today = points["2026-11-12"]
    assert d(today["bank"]) == 850 and d(today["card"]) == -30 and d(today["portfolio"]) == 5200
    assert d(today["net_worth"]) == 6020 and d(today["cash"]) == 0


async def test_net_worth_without_snapshots_uses_month_ends(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    await _txn(db, uid, bank.id, dt.date(2026, 9, 10), "500")
    await _txn(db, uid, bank.id, dt.date(2026, 10, 10), "-200")
    body = (await auth_client.get("/api/dashboard/stats/net-worth", params={"days": 70})).json()
    assert body["first_snapshot"] is None
    assert [(p["date"], d(p["net_worth"])) for p in body["points"]] == [
        ("2026-09-30", 500),
        ("2026-10-31", 300),
        ("2026-11-12", 300),
    ]
    assert all(d(p["portfolio"]) == 0 for p in body["points"])


async def test_net_worth_ignores_other_users_and_account_snapshots_and_validates(
    db, auth_client, client, user
):
    other = await user(email="other@example.com")
    acct = await make_account(db, other.id, name="Theirs", opening_balance=Decimal("777"))
    db.add(
        PortfolioSnapshot(
            user_id=other.id,
            snapshot_date=TODAY,
            total_value=Decimal(9),
            total_cost=Decimal(0),
            total_pnl=Decimal(0),
        )
    )
    await db.flush()
    body = (await auth_client.get("/api/dashboard/stats/net-worth")).json()
    assert {d(p["net_worth"]) for p in body["points"]} == {0} and body["first_snapshot"] is None
    assert body["points"][-1]["date"] == "2026-11-12" and acct.id
    for bad in (0, 3651):
        assert (
            await auth_client.get("/api/dashboard/stats/net-worth", params={"days": bad})
        ).status_code == 422
    assert (await client.get("/api/dashboard/stats/net-worth")).status_code == 401
