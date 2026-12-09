"""Average per category over full months: the service, the dashboard routes and the agent route."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.models.categorization import Category
from app.models.ledger import Transaction, TransactionSplit
from app.models.planning import Budget
from app.services import category_averages
from app.services.category_averages import monthly_equivalent, suggest_budget
from tests.ingest.helpers import make_account

TODAY = dt.date(2026, 11, 12)


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    async def fake(db, user_id):
        return TODAY

    monkeypatch.setattr(category_averages, "user_today", fake)


async def _cat(db, uid, name, *, type="expense", parent_id=None, hue=1):
    row = Category(user_id=uid, name=name, type=type, parent_id=parent_id, color_index=hue)
    db.add(row)
    await db.flush()
    return row


async def _txn(db, uid, account, day, amount, **kw):
    row = Transaction(
        user_id=uid,
        account_id=account.id,
        status=kw.pop("status", "booked"),
        kind=kw.pop("kind", "regular"),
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


def by_name(rows, name):
    return next(r for r in rows if r["name"] == name)


async def _world(db, uid):
    bank = await make_account(db, uid, name="Bank")
    card = await make_account(db, uid, name="Card", kind="card", iban=None, settlement_account_id=bank.id)
    food = await _cat(db, uid, "Food")
    groceries = await _cat(db, uid, "Groceries", parent_id=food.id, hue=2)
    fun = await _cat(db, uid, "Fun", hue=3)
    friends = await _cat(db, uid, "Friends", type="transfer")
    # months of a 3 month window: Aug, Sep, Oct; running month: Nov
    rows = [
        (bank, dt.date(2026, 8, 3), "-100", {"category_id": groceries.id, "merchant": "Market"}),
        (bank, dt.date(2026, 9, 3), "-200", {"category_id": groceries.id, "merchant": "Market"}),
        (bank, dt.date(2026, 10, 3), "-60", {"category_id": groceries.id, "merchant": "Bakery"}),
        (bank, dt.date(2026, 10, 4), "-30", {"category_id": food.id, "merchant": "Deli"}),
        (card, dt.date(2026, 9, 9), "-40", {"category_id": fun.id}),
        (card, dt.date(2026, 10, 9), "15", {"category_id": fun.id}),  # refund only month for Fun
        (bank, dt.date(2026, 11, 2), "-25", {"category_id": groceries.id, "merchant": "Market"}),
        (bank, dt.date(2026, 10, 12), "-500", {"kind": "settlement"}),
        (bank, dt.date(2026, 10, 12), "-300", {"kind": "transfer"}),
        (bank, dt.date(2026, 10, 13), "-70", {"category_id": friends.id}),
        (bank, dt.date(2026, 10, 14), "-9", {"category_id": fun.id, "status": "void"}),
        (bank, dt.date(2026, 7, 30), "-999", {"category_id": fun.id}),  # before the window
        (bank, dt.date(2026, 10, 25), "4000", {"merchant": "Employer"}),
    ]
    for account, day, amount, kw in rows:
        await _txn(db, uid, account, day, amount, **kw)
    return food, groceries, fun


async def test_averages_follow_the_spending_rules_and_roll_up_children(db, auth_client):
    uid = auth_client.user.id
    food, groceries, fun = await _world(db, uid)
    body = (await auth_client.get("/api/dashboard/stats/category-averages", params={"months": 3})).json()
    assert body["currency"] == "CHF" and body["kind"] == "expense"
    assert body["month_labels"] == ["2026-08", "2026-09", "2026-10"]
    assert body["current_month"] == "2026-11"
    food_row = by_name(body["categories"], "Food")
    # Food: own 30 in Oct; Groceries: 100, 200, 60. Rolled up Aug 100, Sep 200, Oct 90.
    assert food_row["own"]["series"] == [0, 0, 30]
    assert food_row["total"]["series"] == [100, 200, 90]
    assert food_row["total"]["monthly_average"] == 130
    assert food_row["total"]["median_month"] == 100
    assert food_row["total"]["min_month"] == 90 and food_row["total"]["max_month"] == 200
    assert food_row["total"]["last_month"] == 90 and food_row["total"]["current_month"] == 25
    assert food_row["total"]["payments"] == 4 and food_row["own"]["payments"] == 1
    assert food_row["suggested_budget"] == 100
    assert [c["name"] for c in food_row["children"]] == ["Groceries"]
    child = food_row["children"][0]
    assert child["total"]["series"] == [100, 200, 60] and child["total"] == child["own"]
    # the own-lines suggestion follows the same rule on the category's own median: none for Food
    # (its own median month is 0), the same as the whole for a category without children
    assert food_row["own_suggested_budget"] is None
    assert child["own_suggested_budget"] == child["suggested_budget"] == 100
    # a refund-only month nets negative; transfers, settlements, void and out-of-window rows are out
    fun_row = by_name(body["categories"], "Fun")
    assert fun_row["total"]["series"] == [0, 40, -15]
    assert fun_row["total"]["payments"] == 2
    names = [r["name"] for r in body["categories"]]
    assert "Friends" not in names
    # totals per month: Aug 100, Sep 200 + 40, Oct 60 + 30 - 15
    assert body["total"]["series"] == [100, 240, 75]
    assert body["total"]["monthly_average"] == pytest.approx(138.33)
    assert sum(r["share"] for r in body["categories"]) == pytest.approx(100, abs=0.1)
    assert names[0] == "Food"  # sorted by average


async def test_income_is_reported_separately(db, auth_client):
    await _world(db, auth_client.user.id)
    body = (
        await auth_client.get(
            "/api/dashboard/stats/category-averages", params={"months": 3, "kind": "income"}
        )
    ).json()
    assert body["kind"] == "income"
    assert [(r["name"], r["total"]["series"]) for r in body["categories"]] == [
        ("Uncategorized", [0, 0, 4000])
    ]
    assert body["categories"][0]["category_id"] is None
    assert body["categories"][0]["suggested_budget"] is None


async def test_no_data(db, auth_client):
    body = (await auth_client.get("/api/dashboard/stats/category-averages")).json()
    assert body["categories"] == [] and body["months_counted"] == 0
    assert body["total"]["monthly_average"] == 0 and body["total"]["series"] == [None] * 6


async def test_a_new_user_is_not_diluted_by_months_before_the_first_row(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    cat = await _cat(db, uid, "Gym")
    await _txn(db, uid, bank, dt.date(2026, 9, 15), "-50", category_id=cat.id)
    await _txn(db, uid, bank, dt.date(2026, 10, 15), "-70", category_id=cat.id)
    body = (await auth_client.get("/api/dashboard/stats/category-averages", params={"months": 6})).json()
    assert body["months_counted"] == 2
    row = body["categories"][0]
    assert row["total"]["series"] == [None, None, None, None, 50, 70]
    assert row["total"]["monthly_average"] == 60 and row["total"]["median_month"] == 60


async def test_a_category_created_this_month_only_has_the_running_month(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    old = await _cat(db, uid, "Rent")
    new = await _cat(db, uid, "Pets")
    await _txn(db, uid, bank, dt.date(2026, 9, 1), "-1000", category_id=old.id)
    await _txn(db, uid, bank, dt.date(2026, 11, 5), "-35", category_id=new.id)
    body = (await auth_client.get("/api/dashboard/stats/category-averages", params={"months": 3})).json()
    pets = by_name(body["categories"], "Pets")
    assert pets["total"]["current_month"] == 35 and pets["total"]["monthly_average"] == 0
    assert pets["total"]["payments"] == 0 and pets["suggested_budget"] is None


async def test_split_lines_count_in_their_own_categories(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    a = await _cat(db, uid, "Alpha")
    b = await _cat(db, uid, "Beta")
    big = await _txn(db, uid, bank, dt.date(2026, 10, 5), "-100", category_id=a.id)
    db.add_all(
        [
            TransactionSplit(user_id=uid, transaction_id=big.id, category_id=a.id, amount=Decimal("-70")),
            TransactionSplit(user_id=uid, transaction_id=big.id, category_id=b.id, amount=Decimal("-30")),
        ]
    )
    await db.flush()
    body = (await auth_client.get("/api/dashboard/stats/category-averages", params={"months": 3})).json()
    assert by_name(body["categories"], "Alpha")["total"]["series"] == [None, None, 70]
    assert by_name(body["categories"], "Beta")["total"]["period_total"] == 30
    assert body["total"]["period_total"] == 100
    assert by_name(body["categories"], "Alpha")["total"]["payments"] == 1


async def test_budget_next_to_the_average_with_its_marker(db, auth_client):
    uid = auth_client.user.id
    food, groceries, fun = await _world(db, uid)
    start = dt.date(2026, 1, 1)
    db.add_all(
        [
            Budget(
                user_id=uid,
                name="G",
                category_id=groceries.id,
                amount=Decimal("100"),
                period="monthly",
                start_date=start,
            ),
            Budget(
                user_id=uid,
                name="F",
                category_id=fun.id,
                amount=Decimal("120"),
                period="yearly",
                start_date=start,
            ),
        ]
    )
    await db.flush()
    body = (await auth_client.get("/api/dashboard/stats/category-averages", params={"months": 3})).json()
    child = by_name(by_name(body["categories"], "Food")["children"], "Groceries")
    assert child["budget"]["monthly"] == 100 and child["budget"]["state"] == "over"  # average 120
    assert child["budget"]["own_average"] == 120
    fun_row = by_name(body["categories"], "Fun")
    assert fun_row["budget"]["monthly"] == 10 and fun_row["budget"]["period"] == "yearly"
    assert fun_row["budget"]["state"] == "under"  # average 8.33 against 10 a month


def test_suggested_budget_steps():
    assert suggest_budget(Decimal("0")) is None
    assert suggest_budget(Decimal("-5")) is None
    assert suggest_budget(Decimal("42.10")) == 45
    assert suggest_budget(Decimal("95")) == 95
    assert suggest_budget(Decimal("99.01")) == 100
    assert suggest_budget(Decimal("101")) == 110
    assert suggest_budget(Decimal("499")) == 500
    assert suggest_budget(Decimal("520")) == 550
    assert monthly_equivalent(Decimal("120"), "yearly") == 10
    assert monthly_equivalent(Decimal("12"), "weekly") == 52


async def test_months_are_bounded(db, auth_client):
    assert (
        await auth_client.get("/api/dashboard/stats/category-averages", params={"months": 0})
    ).status_code == 422
    assert (
        await auth_client.get("/api/dashboard/stats/category-averages", params={"months": 99})
    ).status_code == 422


async def test_another_users_rows_never_show(db, auth_client, user):
    other = await user()
    bank = await make_account(db, other.id)
    cat = await _cat(db, other.id, "Secret")
    await _txn(db, other.id, bank, dt.date(2026, 10, 3), "-500", category_id=cat.id)
    body = (await auth_client.get("/api/dashboard/stats/category-averages")).json()
    assert body["categories"] == []


# --- the category page ---


async def test_category_detail_rolls_up_children_and_lists_receivers(db, auth_client):
    uid = auth_client.user.id
    food, groceries, fun = await _world(db, uid)
    body = (await auth_client.get(f"/api/dashboard/stats/categories/{food.id}", params={"months": 3})).json()
    assert body["category"]["name"] == "Food" and body["category"]["parent_name"] is None
    assert body["this_month"] == 25 and body["last_month"] == 90 and body["monthly_average"] == 130
    assert [m["month"] for m in body["months_list"]] == ["2026-08", "2026-09", "2026-10", "2026-11"]
    assert body["months_list"][-1]["running"] is True
    assert [(m["merchant"], m["total"]) for m in body["top_merchants"]] == [
        ("Market", 300),
        ("Bakery", 60),
        ("Deli", 30),
    ]
    assert [(c["name"], c["total_in_period"]) for c in body["children"]] == [("Groceries", 360)]
    assert body["own_this_month"] == 0
    child = (await auth_client.get(f"/api/dashboard/stats/categories/{groceries.id}")).json()
    assert child["category"]["parent_name"] == "Food" and child["children"] == []
    assert child["months"] == 12 and len(child["months_list"]) == 13


async def test_category_detail_budget_and_unknown_category(db, auth_client, user):
    uid = auth_client.user.id
    food, groceries, fun = await _world(db, uid)
    db.add(
        Budget(
            user_id=uid,
            name="G",
            category_id=groceries.id,
            amount=Decimal("100"),
            period="monthly",
            start_date=dt.date(2026, 1, 1),
        )
    )
    await db.flush()
    body = (await auth_client.get(f"/api/dashboard/stats/categories/{groceries.id}")).json()
    assert [b["amount"] for b in body["budgets"]] == [100]
    assert (
        await auth_client.get("/api/dashboard/stats/categories/00000000-0000-4000-8000-0000000000aa")
    ).status_code == 404
    other = await user()
    foreign = await _cat(db, other.id, "Foreign")
    assert (await auth_client.get(f"/api/dashboard/stats/categories/{foreign.id}")).status_code == 404


async def test_category_detail_for_an_income_category(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    salary = await _cat(db, uid, "Salary", type="income")
    await _txn(db, uid, bank, dt.date(2026, 10, 25), "4000", category_id=salary.id, merchant="Employer")
    body = (
        await auth_client.get(f"/api/dashboard/stats/categories/{salary.id}", params={"months": 3})
    ).json()
    assert body["kind"] == "income" and body["last_month"] == 4000
    assert body["suggested_budget"] is None


async def test_money_out_under_an_income_category_is_not_spending(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    income = await _cat(db, uid, "Pay", type="income")
    shop = await _cat(db, uid, "Shop")
    await _txn(db, uid, bank, dt.date(2026, 10, 3), "-40", category_id=shop.id)
    await _txn(db, uid, bank, dt.date(2026, 10, 4), "-25", category_id=income.id)  # repayment
    await _txn(db, uid, bank, dt.date(2026, 10, 5), "3000", category_id=income.id)
    body = (await auth_client.get("/api/dashboard/stats/category-averages", params={"months": 1})).json()
    assert [r["name"] for r in body["categories"]] == ["Shop"]
    assert body["total"]["series"] == [40]
    inc = (
        await auth_client.get(
            "/api/dashboard/stats/category-averages", params={"months": 1, "kind": "income"}
        )
    ).json()
    assert [(r["name"], r["total"]["series"]) for r in inc["categories"]] == [("Pay", [3000])]
