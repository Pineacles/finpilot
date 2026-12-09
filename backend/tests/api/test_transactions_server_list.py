"""The transaction list the Activity page pages through: account, chip and text filters, and the
facets (chip counts, months, one month's card) over every row."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from app.models.categorization import Category
from app.models.ledger import Transaction
from tests.ingest.helpers import make_account


async def _txn(
    db,
    uid,
    account,
    day,
    amount,
    merchant="Kiosk",
    *,
    kind="regular",
    status="booked",
    category=None,
    notes=None,
    review=False,
    source="manual",
):
    row = Transaction(
        user_id=uid,
        account_id=account.id,
        status=status,
        kind=kind,
        date=day,
        amount=Decimal(amount),
        currency="CHF",
        merchant=merchant,
        source=source,
        category_id=category.id if category else None,
        notes=notes,
        needs_review=review,
    )
    if status == "booked":
        row.booking_date = day
    else:
        row.pending_expires_at = dt.datetime(2099, 1, 1, tzinfo=dt.UTC)
    db.add(row)
    await db.flush()
    return row


async def _world(db, uid):
    bank = await make_account(db, uid, name="Bank")
    card = await make_account(db, uid, name="Card", iban=None)
    food = Category(user_id=uid, name="Bakery goods", type="expense", color_index=1)
    db.add(food)
    await db.flush()
    await _txn(db, uid, bank, dt.date(2026, 1, 5), "-12.50", "Corner shop", category=food)
    await _txn(db, uid, bank, dt.date(2026, 1, 9), "-40", "Fuel stop", notes="road trip", review=True)
    await _txn(db, uid, card, dt.date(2026, 2, 2), "-7", "Tea house")
    await _txn(db, uid, card, dt.date(2026, 2, 3), "-300", "Card bill", kind="settlement")
    await _txn(db, uid, card, dt.date(2026, 2, 4), "-9", "Bus ticket", status="pending")
    await _txn(db, uid, bank, dt.date(2026, 2, 20), "2500", "Employer")
    return bank, card


async def _names(client, **params):
    r = await client.get("/api/dashboard/transactions", params={"limit": 50, **params})
    assert r.status_code == 200, r.text
    return [t["merchant"] for t in r.json()]


async def test_filters_by_account_uncategorized_and_transfers(auth_client, db):
    bank, card = await _world(db, auth_client.user.id)
    assert set(await _names(auth_client, account_id=bank.id)) == {"Corner shop", "Fuel stop", "Employer"}
    assert "Card bill" in await _names(auth_client, transfers="true")
    assert await _names(auth_client, transfers="true") == ["Card bill"]
    assert "Card bill" not in await _names(auth_client, transfers="false")
    unc = await _names(auth_client, uncategorized="true", transfers="false")
    assert "Corner shop" not in unc and "Card bill" not in unc and "Tea house" in unc


async def test_search_reaches_notes_category_and_amount(auth_client, db):
    await _world(db, auth_client.user.id)
    assert await _names(auth_client, search="road trip") == ["Fuel stop"]
    assert await _names(auth_client, search="bakery") == ["Corner shop"]
    assert await _names(auth_client, search="12.5") == ["Corner shop"]
    assert await _names(auth_client, search="12,50") == ["Corner shop"]
    assert await _names(auth_client, search="nothing like this") == []


async def test_month_bounds_and_paging_are_stable(auth_client, db):
    await _world(db, auth_client.user.id)
    feb = await _names(auth_client, from_date="2026-02-01", to_date="2026-02-28")
    assert set(feb) == {"Tea house", "Card bill", "Bus ticket", "Employer"}
    first = await auth_client.get("/api/dashboard/transactions", params={"limit": 2, "offset": 0})
    second = await auth_client.get("/api/dashboard/transactions", params={"limit": 2, "offset": 2})
    ids = [t["id"] for t in first.json() + second.json()]
    assert len(ids) == len(set(ids)) == 4


async def test_facets_count_every_row_and_pick_a_month(auth_client, db):
    await _world(db, auth_client.user.id)
    r = await auth_client.get("/api/dashboard/transactions/facets", params={"month": "2026-02"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["months"] == ["2026-02", "2026-01"]
    assert (body["pending"], body["review"], body["transfers"], body["uncategorized"]) == (1, 1, 1, 4)
    assert body["month"] == "2026-02"
    assert body["spent"] == 16.0 and body["pending_spent"] == 9.0
    assert body["income"] == 2500.0 and body["transfers_volume"] == 300.0
    jan = (await auth_client.get("/api/dashboard/transactions/facets", params={"month": "2026-01"})).json()
    assert jan["spent"] == 52.5 and jan["income"] == 0
    other = (await auth_client.get("/api/dashboard/transactions/facets", params={"month": "1999-01"})).json()
    assert other["month"] in other["months"]


async def test_facets_validate_the_month(auth_client):
    r = await auth_client.get("/api/dashboard/transactions/facets", params={"month": "June"})
    assert r.status_code == 422


async def test_month_card_follows_the_statistics_spending_rule(auth_client, db):
    """A payment filed under a transfer category, and money out under an income category, are not
    spending: the card must show what the statistics page shows."""
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    transfer_cat = Category(user_id=uid, name="To a friend", type="transfer", color_index=1)
    income_cat = Category(user_id=uid, name="Salary back", type="income", color_index=2)
    shop = Category(user_id=uid, name="Shops", type="expense", color_index=3)
    db.add_all([transfer_cat, income_cat, shop])
    await db.flush()
    await _txn(db, uid, bank, dt.date(2026, 3, 2), "-20", "Shop", category=shop)
    await _txn(db, uid, bank, dt.date(2026, 3, 3), "-70", "A friend", category=transfer_cat)
    await _txn(db, uid, bank, dt.date(2026, 3, 4), "-30", "Repayment", category=income_cat)
    await db.commit()
    facets = (await auth_client.get("/api/dashboard/transactions/facets", params={"month": "2026-03"})).json()
    assert facets["spent"] == 20.0
    stats = (await auth_client.get("/api/dashboard/stats/spending-by-month", params={"months": 12})).json()
    march = next(m for m in stats["months"] if m["month"] == "2026-03")
    assert float(march["total"]) == facets["spent"]
    month = (await auth_client.get("/api/dashboard/month-summary")).json()
    assert month["spent"]["total"] is not None  # the overview tile reads the same rule (spent_between)


async def test_derived_rows_stay_out_of_pending_and_no_category_counts(auth_client, db):
    uid = auth_client.user.id
    card = await make_account(db, uid, name="Card", iban=None)
    day = dt.date(2026, 3, 3)
    await _txn(
        db,
        uid,
        card,
        day,
        "2090.40",
        "Card bill payment",
        kind="settlement",
        status="pending",
        source="derived",
    )
    await _txn(
        db,
        uid,
        card,
        day,
        "-2090.40",
        "Card spending not itemised",
        kind="adjustment",
        status="pending",
        source="derived",
    )
    await _txn(db, uid, card, day, "-9", "Bus ticket", status="pending")
    body = (await auth_client.get("/api/dashboard/transactions/facets", params={"month": "2026-03"})).json()
    assert body["pending"] == 1
    assert body["uncategorized"] == 1
    assert body["transfers"] == 1
    rows = (await auth_client.get("/api/dashboard/transactions", params={"limit": 50})).json()
    assert {r["merchant"]: r["derived"] for r in rows} == {
        "Card bill payment": True,
        "Card spending not itemised": True,
        "Bus ticket": False,
    }
    unc = await _names(auth_client, uncategorized="true", transfers="false")
    assert unc == ["Bus ticket"]
