"""Split transactions (allocations that statistics and budgets count) and the budget month and update routes."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models.categorization import Category
from app.models.ledger import Transaction, TransactionSplit
from app.services import budget_service, stats
from tests.ingest.helpers import make_account

TODAY = dt.date(2026, 11, 12)
D = Decimal


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    async def fake(db, user_id):
        return TODAY

    monkeypatch.setattr(budget_service, "user_today", fake)
    monkeypatch.setattr(stats, "user_today", fake)


async def _world(db, uid):
    bank = await make_account(db, uid, name="Bank")
    cats = {}
    for name in ("Groceries", "Household", "Dining"):
        cat = Category(user_id=uid, name=name, type="expense")
        db.add(cat)
        await db.flush()
        cats[name] = cat.id

    def add(day, amount, merchant, cat):
        db.add(
            Transaction(
                user_id=uid, account_id=bank.id, status="booked", kind="regular", date=day, amount=D(amount),
                currency="CHF", merchant=merchant, source="manual", category_id=cats[cat],
            )
        )  # fmt: skip

    add(dt.date(2026, 11, 3), "-100.00", "Market", "Groceries")
    add(dt.date(2026, 11, 5), "-40.00", "Bistro", "Dining")
    add(dt.date(2026, 10, 20), "-30.00", "Market", "Groceries")
    await db.commit()
    rows = (await db.execute(select(Transaction).where(Transaction.merchant == "Market"))).scalars().all()
    big = next(t for t in rows if t.amount == D("-100.00"))
    return big, cats


def _parts(cats, groceries="60.00", household="40.00"):
    return {
        "parts": [
            {"category_id": cats["Groceries"], "amount": groceries, "note": "food"},
            {"category_id": cats["Household"], "amount": household},
        ]
    }


async def _spent(client, **params):
    body = (
        await client.get("/api/dashboard/stats/monthly", params={"year": 2026, "month": 11, **params})
    ).json()
    return {c["name"]: D(str(c["total"])) for c in body["categories"]}, D(str(body["summary"]["expenses"]))


async def test_a_split_moves_spending_between_categories_and_keeps_the_totals(db, auth_client):
    big, cats = await _world(db, auth_client.user.id)
    before, total_before = await _spent(auth_client)
    assert before == {"Groceries": D(100), "Dining": D(40)}

    resp = await auth_client.put(f"/api/dashboard/transactions/{big.id}/splits", json=_parts(cats))
    assert resp.status_code == 200, resp.text
    assert [(p["category_name"], p["amount"], p["note"]) for p in resp.json()] == [
        ("Groceries", 60.0, "food"),
        ("Household", 40.0, None),
    ]
    after, total_after = await _spent(auth_client)
    assert after == {"Groceries": D(60), "Household": D(40), "Dining": D(40)}
    assert total_after == total_before == D(140)  # the sum never moves

    detail = (await auth_client.get(f"/api/dashboard/transactions/{big.id}")).json()
    assert [(s["category_name"], s["amount"]) for s in detail["splits"]] == [
        ("Groceries", 60.0),
        ("Household", 40.0),
    ]
    row = next(t for t in (await auth_client.get("/api/dashboard/transactions")).json() if t["id"] == big.id)
    assert row["split_count"] == 2
    stored = (
        (await db.execute(select(TransactionSplit.amount).order_by(TransactionSplit.position)))
        .scalars()
        .all()
    )
    assert stored == [D("-60.00"), D("-40.00")]  # the sign of the transaction

    # replacing and undoing
    again = await auth_client.put(
        f"/api/dashboard/transactions/{big.id}/splits", json=_parts(cats, "10.00", "90.00")
    )
    assert again.status_code == 200
    assert (await db.execute(select(func.count()).select_from(TransactionSplit))).scalar_one() == 2
    assert (await auth_client.delete(f"/api/dashboard/transactions/{big.id}/splits")).status_code == 200
    restored, _ = await _spent(auth_client)
    assert restored == before


async def test_budgets_count_the_parts_and_a_month_can_be_asked(db, auth_client):
    big, cats = await _world(db, auth_client.user.id)
    for name, cat, amount in (("Groceries", "Groceries", "200"), ("Home", "Household", "100")):
        created = await auth_client.post(
            "/api/dashboard/budgets",
            json={"name": name, "category_id": cats[cat], "amount": amount, "start_date": "2026-01-01"},
        )
        assert created.status_code == 200, created.text
    await auth_client.put(f"/api/dashboard/transactions/{big.id}/splits", json=_parts(cats))

    spent = {b["name"]: b["spent"] for b in (await auth_client.get("/api/dashboard/budgets")).json()}
    assert spent == {"Groceries": 60.0, "Home": 40.0}
    october = {
        b["name"]: b["spent"]
        for b in (await auth_client.get("/api/dashboard/budgets", params={"month": "2026-10"})).json()
    }
    assert october == {"Groceries": 30.0, "Home": 0.0}
    assert (await auth_client.get("/api/dashboard/budgets", params={"month": "2026-13"})).status_code == 422
    assert (await auth_client.get("/api/dashboard/budgets", params={"month": "nov"})).status_code == 422


async def test_split_validation_and_ownership(db, auth_client, user):
    big, cats = await _world(db, auth_client.user.id)
    url = f"/api/dashboard/transactions/{big.id}/splits"
    off = await auth_client.put(url, json=_parts(cats, "60.00", "39.99"))
    assert off.status_code == 422 and "must be equal" in off.json()["detail"]
    for bad in (
        {"parts": [{"category_id": cats["Groceries"], "amount": "100.00"}]},  # one part
        _parts(cats, "-60.00", "160.00"),  # a negative part
        _parts(cats, "0", "100.00"),
    ):  # a zero part
        assert (await auth_client.put(url, json=bad)).status_code == 422
    assert (await db.execute(select(func.count()).select_from(TransactionSplit))).scalar_one() == 0

    other = await user(email="other@example.com")
    foreign = Category(user_id=other.id, name="Theirs", type="expense")
    db.add(foreign)
    await db.commit()
    stranger = _parts(cats)
    stranger["parts"][1]["category_id"] = foreign.id
    assert (await auth_client.put(url, json=stranger)).status_code == 404  # another user's category
    missing = "00000000-0000-4000-8000-0000000000aa"
    assert (
        await auth_client.put(f"/api/dashboard/transactions/{missing}/splits", json=_parts(cats))
    ).status_code == 404
    assert (await auth_client.delete(f"/api/dashboard/transactions/{missing}/splits")).status_code == 404


async def test_one_user_cannot_split_or_see_anothers_transaction(db, auth_client, user):
    other = await user(email="other@example.com")
    theirs, ocats = await _world(db, other.id)
    resp = await auth_client.put(f"/api/dashboard/transactions/{theirs.id}/splits", json=_parts(ocats))
    assert resp.status_code == 404
    assert (await auth_client.delete(f"/api/dashboard/transactions/{theirs.id}/splits")).status_code == 404


async def test_a_category_set_on_the_transaction_ends_the_split(db, auth_client):
    big, cats = await _world(db, auth_client.user.id)
    await auth_client.put(f"/api/dashboard/transactions/{big.id}/splits", json=_parts(cats))
    resp = await auth_client.patch(
        f"/api/dashboard/transactions/{big.id}",
        json={"category_id": cats["Dining"], "apply_category_to_all": False},
    )
    assert resp.status_code == 200
    by_cat, _ = await _spent(auth_client)
    assert by_cat == {"Dining": D(140)}


async def test_a_refund_splits_into_positive_parts(db, auth_client):
    uid = auth_client.user.id
    card = await make_account(db, uid, name="Card", kind="card", iban=None)
    cats = {}
    for name in ("A", "B"):
        c = Category(user_id=uid, name=name, type="expense")
        db.add(c)
        await db.flush()
        cats[name] = c.id
    refund = Transaction(
        user_id=uid, account_id=card.id, status="booked", kind="regular", date=dt.date(2026, 11, 2),
        amount=D("30.00"), currency="CHF", merchant="Shop", source="manual",
    )  # fmt: skip
    db.add(refund)
    await db.commit()
    resp = await auth_client.put(
        f"/api/dashboard/transactions/{refund.id}/splits",
        json={
            "parts": [
                {"category_id": cats["A"], "amount": "12.50"},
                {"category_id": cats["B"], "amount": "17.50"},
            ]
        },
    )
    assert resp.status_code == 200
    by_cat, total = await _spent(auth_client)
    assert by_cat == {"A": D("-12.50"), "B": D("-17.50")} and total == D("-30.00")


async def test_budget_update_changes_only_what_is_sent(db, auth_client):
    _, cats = await _world(db, auth_client.user.id)
    created = (
        await auth_client.post(
            "/api/dashboard/budgets",
            json={
                "name": "Eating out",
                "category_id": cats["Dining"],
                "amount": "300",
                "start_date": "2026-01-01",
            },
        )
    ).json()
    url = f"/api/dashboard/budgets/{created['id']}"
    moved = await auth_client.patch(url, json={"amount": "350"})
    assert moved.status_code == 200
    body = moved.json()
    assert body["amount"] == 350.0 and body["name"] == "Eating out" and body["category_id"] == cats["Dining"]
    assert body["spent"] == 40.0 and body["remaining"] == 310.0
    overall = (await auth_client.patch(url, json={"category_id": None, "name": "All food"})).json()
    assert overall["category_id"] is None and overall["name"] == "All food" and overall["amount"] == 350.0
    assert (await auth_client.patch(url, json={"amount": "-1"})).status_code == 422
    assert (await auth_client.patch(url, json={"period": "daily"})).status_code == 422
    assert (
        await auth_client.patch(url, json={"category_id": "00000000-0000-4000-8000-0000000000aa"})
    ).status_code == 404


async def test_budget_update_is_per_user(db, auth_client, user):
    other = await user(email="other@example.com")
    _, cats = await _world(db, other.id)
    from app.models.planning import Budget

    b = Budget(
        user_id=other.id, name="Theirs", amount=D(10), period="monthly", start_date=dt.date(2026, 1, 1)
    )
    db.add(b)
    await db.commit()
    assert (
        await auth_client.patch(f"/api/dashboard/budgets/{b.id}", json={"amount": "99"})
    ).status_code == 404
