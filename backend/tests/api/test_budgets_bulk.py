"""Creating several budgets in one request, and the one-step Undo."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select

from app.models.categorization import Category
from app.models.planning import Budget


async def _cat(db, uid, name):
    row = Category(user_id=uid, name=name, type="expense", color_index=1)
    db.add(row)
    await db.commit()
    return row


def _item(category_id, name, amount="120.00"):
    return {
        "name": name,
        "category_id": category_id,
        "amount": amount,
        "period": "monthly",
        "start_date": "2026-12-01",
    }


async def _count(db) -> int:
    return (await db.execute(select(func.count()).select_from(Budget))).scalar_one()


async def test_bulk_create_makes_every_budget_in_order(db, auth_client):
    a = await _cat(db, auth_client.user.id, "Groceries")
    b = await _cat(db, auth_client.user.id, "Cafes")
    r = await auth_client.post(
        "/api/dashboard/budgets/bulk",
        json={"budgets": [_item(a.id, "Groceries", "450.00"), _item(b.id, "Cafes", "60.00")]},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert [x["name"] for x in body] == ["Groceries", "Cafes"]
    assert [x["amount"] for x in body] == ["450.00", "60.00"] or [float(x["amount"]) for x in body] == [
        450.0,
        60.0,
    ]
    assert await _count(db) == 2


async def test_bulk_create_is_all_or_none(db, auth_client, user):
    mine = await _cat(db, auth_client.user.id, "Groceries")
    other = await user(email="other-bulk@example.com")
    theirs = await _cat(db, other.id, "Theirs")
    r = await auth_client.post(
        "/api/dashboard/budgets/bulk",
        json={"budgets": [_item(mine.id, "Groceries"), _item(theirs.id, "Theirs")]},
    )
    assert r.status_code == 404
    assert await _count(db) == 0


async def test_bulk_create_validates_the_list(auth_client):
    assert (await auth_client.post("/api/dashboard/budgets/bulk", json={"budgets": []})).status_code == 422
    too_many = {"budgets": [_item(None, f"B{i}") for i in range(101)]}
    assert (await auth_client.post("/api/dashboard/budgets/bulk", json=too_many)).status_code == 422


async def test_bulk_delete_undoes_the_create_and_skips_foreign_ids(db, auth_client, user):
    a = await _cat(db, auth_client.user.id, "Groceries")
    b = await _cat(db, auth_client.user.id, "Cafes")
    made = (
        await auth_client.post(
            "/api/dashboard/budgets/bulk", json={"budgets": [_item(a.id, "Groceries"), _item(b.id, "Cafes")]}
        )
    ).json()
    other = await user(email="other-bulk2@example.com")
    foreign = Budget(
        user_id=other.id,
        name="Theirs",
        amount=10,
        period="monthly",
        start_date=dt.date(2026, 12, 1),
    )
    db.add(foreign)
    await db.commit()
    ids = [m["id"] for m in made] + [foreign.id]
    r = await auth_client.post("/api/dashboard/budgets/bulk-delete", json={"ids": ids})
    assert r.status_code == 200 and r.json()["deleted"] == 2
    assert await _count(db) == 1  # only the other user's budget is left


async def test_budget_reports_how_spread_out_its_spending_is(db, auth_client):
    import datetime as dt
    from decimal import Decimal

    from app.models.ledger import Transaction
    from tests.ingest.helpers import make_account

    uid = auth_client.user.id
    cat = await _cat(db, uid, "Groceries")
    bank = await make_account(db, uid, name="Bank")
    # Two payments on one day, a third on another day, and one in a different month.
    for day, amount in [
        (dt.date(2026, 12, 2), "20"),
        (dt.date(2026, 12, 2), "30"),
        (dt.date(2026, 12, 5), "15"),
        (dt.date(2026, 11, 28), "99"),
    ]:
        db.add(
            Transaction(
                user_id=uid, account_id=bank.id, status="booked", kind="regular", date=day, booking_date=day,
                amount=Decimal(f"-{amount}"), currency="CHF", merchant="Shop", source="manual", category_id=cat.id,
            )
        )  # fmt: skip
    await db.commit()
    made = await auth_client.post("/api/dashboard/budgets", json={**_item(cat.id, "Groceries", "300.00")})
    assert made.status_code in (200, 201), made.text
    rows = (await auth_client.get("/api/dashboard/budgets", params={"month": "2026-12"})).json()
    row = next(r for r in rows if r["name"] == "Groceries")
    assert (row["payment_count"], row["payment_days"]) == (3, 2)
    assert float(row["spent"]) == 65.0
