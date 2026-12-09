"""Statistics page: spending per month by category, and net worth over time."""

from __future__ import annotations

import datetime as dt
import itertools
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
    assert body["resolution"] == "daily"
    points = {p["date"]: p for p in body["points"]}
    assert len(points) == 61 and min(points) == "2026-09-13" and max(points) == "2026-11-12"
    sep = points["2026-09-30"]  # a day with no row still has a point; portfolio carried from July
    assert (d(sep["portfolio"]), d(sep["bank"])) == (4000, 1000)
    oct15 = points["2026-10-15"]
    assert (d(oct15["portfolio"]), d(oct15["bank"]), d(oct15["card"])) == (5000, 900, 0)
    assert d(oct15["net_worth"]) == 5900
    assert d(points["2026-11-01"]["net_worth"]) == 6100
    assert d(points["2026-11-05"]["bank"]) == 850  # the pending row counts, as on the dashboard
    today = points["2026-11-12"]
    assert d(today["bank"]) == 850 and d(today["card"]) == -30 and d(today["portfolio"]) == 5200
    assert d(today["net_worth"]) == 6020 and d(today["cash"]) == 0


async def test_net_worth_is_a_daily_sawtooth(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank", opening_balance=Decimal("100"))
    await _txn(db, uid, bank.id, dt.date(2026, 10, 25), "5000", merchant="Salary")
    await _txn(db, uid, bank.id, dt.date(2026, 10, 26), "-1200")
    await _txn(db, uid, bank.id, dt.date(2026, 10, 26), "-300")
    await _txn(db, uid, bank.id, dt.date(2026, 10, 29), "-2000")
    await _txn(db, uid, bank.id, dt.date(2026, 11, 3), "-400", status="void")
    await _txn(db, uid, bank.id, dt.date(2026, 11, 4), "-1500")
    await _txn(db, uid, bank.id, dt.date(2026, 11, 10), "5000", merchant="Salary")
    body = (await auth_client.get("/api/dashboard/stats/net-worth", params={"days": 20})).json()
    got = [(p["date"], d(p["net_worth"])) for p in body["points"]]
    assert (
        len(got) == 19 and got[0][0] == "2026-10-25" and got[-1][0] == "2026-11-12"
    )  # starts at the first row
    series = dict(got)
    assert series["2026-10-25"] == 5100  # payday jump
    assert series["2026-10-26"] == 3600  # two debits on one day
    assert series["2026-10-28"] == 3600 and series["2026-10-29"] == 1600  # flat, then a drop
    assert series["2026-11-03"] == 1600  # a void row never moves the line
    assert series["2026-11-04"] == 100
    assert series["2026-11-09"] == 100 and series["2026-11-10"] == 5100
    assert series["2026-11-12"] == 5100
    steps = [b - a for (_, a), (_, b) in itertools.pairwise(got)]
    assert sum(1 for x in steps if x > 0) == 1 and sum(1 for x in steps if x < 0) == 3


async def test_net_worth_moves_on_booking_date_and_sums_accounts(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank", opening_balance=Decimal("1000"))
    cash = await make_account(db, uid, name="Wallet", kind="cash", iban=None, opening_balance=Decimal("50"))
    card = await make_account(db, uid, name="Card", kind="card", iban=None)
    await _txn(db, uid, bank.id, dt.date(2026, 11, 1), "0")  # the first day with data
    # bought on the 2nd, but the bank only booked it on the 5th: the balance moves on the 5th
    await _txn(db, uid, bank.id, dt.date(2026, 11, 2), "-200", booking_date=dt.date(2026, 11, 5))
    await _txn(db, uid, cash.id, dt.date(2026, 11, 6), "-20")
    await _txn(db, uid, card.id, dt.date(2026, 11, 7), "-80")
    body = (await auth_client.get("/api/dashboard/stats/net-worth", params={"days": 10})).json()
    pts = {p["date"]: p for p in body["points"]}
    assert d(pts["2026-11-04"]["bank"]) == 1000 and d(pts["2026-11-05"]["bank"]) == 800
    assert d(pts["2026-11-05"]["net_worth"]) == 850
    assert d(pts["2026-11-06"]["cash"]) == 30 and d(pts["2026-11-06"]["net_worth"]) == 830
    last = pts["2026-11-12"]
    assert (d(last["bank"]), d(last["cash"]), d(last["card"])) == (800, 30, -80)
    assert d(last["net_worth"]) == 750


async def test_net_worth_long_range_is_weekly_and_keeps_peaks_and_troughs(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    start = dt.date(2024, 1, 1)
    await _txn(db, uid, bank.id, start, "100")
    # one short spike on a Wednesday of a week, a deep one-day dip in another
    await _txn(db, uid, bank.id, dt.date(2024, 1, 10), "9000")
    await _txn(db, uid, bank.id, dt.date(2024, 1, 11), "-9000")
    await _txn(db, uid, bank.id, dt.date(2024, 3, 5), "-400")
    await _txn(db, uid, bank.id, dt.date(2024, 3, 6), "400")
    body = (await auth_client.get("/api/dashboard/stats/net-worth", params={"days": 1400})).json()
    assert body["resolution"] == "weekly"
    pts = body["points"]
    assert len(pts) < 700 and pts[0]["date"] == "2024-01-01" and pts[-1]["date"] == "2026-11-12"
    values = {p["date"]: d(p["net_worth"]) for p in pts}
    assert max(values.values()) == 9100 and values["2024-01-10"] == 9100  # the spike survives
    assert min(values.values()) == -300 and values["2024-03-05"] == -300  # so does the dip
    assert list(values) == sorted(values)


async def test_net_worth_without_data_is_one_point_today(db, auth_client):
    body = (await auth_client.get("/api/dashboard/stats/net-worth", params={"days": 3650})).json()
    assert [p["date"] for p in body["points"]] == ["2026-11-12"]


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


async def test_spending_by_month_leaves_out_money_out_under_an_income_category(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    pay = await _cat(db, uid, "Pay", 1, type="income")
    shop = await _cat(db, uid, "Shop", 2)
    await _txn(db, uid, bank.id, dt.date(2026, 11, 3), "-40", category_id=shop.id)
    await _txn(db, uid, bank.id, dt.date(2026, 11, 4), "-25", category_id=pay.id)
    body = (await auth_client.get("/api/dashboard/stats/spending-by-month", params={"months": 1})).json()
    nov = body["months"][0]
    assert [c["name"] for c in nov["categories"]] == ["Shop"] and d(nov["total"]) == 40
    assert [e["name"] for e in body["legend"]] == ["Shop"]
