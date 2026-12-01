"""The names check: one row per shop, applied to every line, never overriding the owner."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from app.models.categorization import Category
from app.models.ledger import Transaction
from app.services.defaults import seed_defaults
from tests.ingest.helpers import make_account


def d(value: object) -> Decimal:
    return Decimal(str(value))


async def _line(db, uid, account_id, raw, chf, *, day=dt.date(2026, 10, 5), **kw):
    row = Transaction(
        user_id=uid,
        account_id=account_id,
        date=day,
        amount=Decimal(chf),
        currency="CHF",
        merchant=kw.pop("merchant", "Unknown"),
        merchant_raw=raw,
        description=kw.pop("description", raw),
        source="manual",
        **kw,
    )
    db.add(row)
    await db.flush()
    return row


async def _world(db, uid):
    await seed_defaults(db, uid)
    bank = await make_account(db, uid, name="Bank")
    for i, day in enumerate((3, 10, 17)):  # three Migros lines with different numbers
        await _line(
            db,
            uid,
            bank.id,
            f"MIGROS M ZUERICH {1000 + i}",
            "-20",
            day=dt.date(2026, 10, day),
            merchant="Migros",
        )
    for day in (4, 11):
        await _line(
            db, uid, bank.id, "SWISSCHARGE AG ZUERICH", "-30", day=dt.date(2026, 10, day), merchant="Swisscom"
        )
    await _line(db, uid, bank.id, "KIOSK AM BAHNHOF", "-5")
    return bank


async def test_rows_group_by_shop_and_sort_loose_guesses_first(db, auth_client):
    uid = auth_client.user.id
    await _world(db, uid)
    body = (await auth_client.get("/api/dashboard/names", params={"show": "all"})).json()
    by_key = {r["key"]: r for r in body["rows"]}
    assert set(by_key) == {"migros m zuerich", "swisscharge ag zuerich", "kiosk am bahnhof"}
    migros = by_key["migros m zuerich"]
    assert migros["count"] == 3 and d(migros["total"]) == -60 and migros["first_date"] == "2026-10-03"
    assert migros["examples"][0].startswith("MIGROS M ZUERICH") and len(migros["examples"]) == 3
    assert body["progress"]["rows"] == 3 and body["progress"]["checked"] == 0
    # no loose guesses here, so the order is money times count: Migros, SwissCharge, kiosk
    assert [r["key"] for r in body["rows"]] == [
        "migros m zuerich",
        "swisscharge ag zuerich",
        "kiosk am bahnhof",
    ]


async def test_rename_teaches_the_merchant_and_reports_hand_set_lines(db, auth_client):
    uid = auth_client.user.id
    bank = await _world(db, uid)
    charging = (await auth_client.get("/api/dashboard/merchants")).json()
    assert any(m["name"] == "SwissCharge" for m in charging)
    mobile = Category(user_id=uid, name="Fun", type="expense", color_index=2)
    db.add(mobile)
    await db.flush()
    lines = (
        await db.execute(
            Transaction.__table__.select().where(Transaction.merchant_raw == "SWISSCHARGE AG ZUERICH")
        )
    ).all()
    assert len(lines) == 2
    first = await db.get(Transaction, lines[0].id)
    first.category_id, first.category_source = mobile.id, "user"
    await db.flush()
    assert bank

    res = (
        await auth_client.post(
            "/api/dashboard/names/rename",
            json={"key": "swisscharge ag zuerich", "merchant_name": "SwissCharge"},
        )
    ).json()
    assert res["updated"] == 2 and res["pattern"] == "swisscharge ag zuerich"
    await db.refresh(first)
    assert first.merchant == "SwissCharge" and first.category_id == mobile.id  # the hand-set category stays
    assert res["skipped_user_set"] == 1 and res["category_changed"] == 1

    again = (
        await auth_client.post(
            "/api/dashboard/names/rename",
            json={
                "key": "swisscharge ag zuerich",
                "merchant_name": "SwissCharge",
                "overwrite_user_set": True,
            },
        )
    ).json()
    assert again["skipped_user_set"] == 0
    await db.refresh(first)
    assert first.category_id != mobile.id  # asked, so replaced

    rows = {
        r["key"]: r
        for r in (await auth_client.get("/api/dashboard/names", params={"show": "all"})).json()["rows"]
    }
    assert rows["swisscharge ag zuerich"]["merchant"] == "SwissCharge"


async def test_category_change_check_progress_and_filters(db, auth_client):
    uid = auth_client.user.id
    await _world(db, uid)
    cats = {c["name"]: c["id"] for c in (await auth_client.get("/api/dashboard/categories")).json()}
    res = (
        await auth_client.post(
            "/api/dashboard/names/category", json={"key": "kiosk am bahnhof", "category_id": cats["Dining"]}
        )
    ).json()
    assert res["updated"] == 1 and res["category_changed"] == 1
    unc = (await auth_client.get("/api/dashboard/names", params={"show": "uncategorised"})).json()
    assert "kiosk am bahnhof" not in {r["key"] for r in unc["rows"]}

    await auth_client.post("/api/dashboard/names/check", json={"keys": ["migros m zuerich"]})
    body = (await auth_client.get("/api/dashboard/names")).json()  # default: unchecked
    assert "migros m zuerich" not in {r["key"] for r in body["rows"]}
    assert body["progress"]["checked"] == 1 and 0 < d(body["progress"]["money_share_checked"]) < 1
    found = (
        await auth_client.get("/api/dashboard/names", params={"show": "all", "search": "bahnhof"})
    ).json()
    assert [r["key"] for r in found["rows"]] == ["kiosk am bahnhof"]
    await auth_client.post(
        "/api/dashboard/names/check", json={"keys": ["migros m zuerich"], "checked": False}
    )
    assert (await auth_client.get("/api/dashboard/names")).json()["progress"]["checked"] == 0


async def test_merge_and_split_and_trip_rows_are_left_out(db, auth_client):
    uid = auth_client.user.id
    bank = await _world(db, uid)
    await _line(db, uid, bank.id, "MIGROS ZUERICH HB", "-8", merchant="Unknown")
    res = (
        await auth_client.post(
            "/api/dashboard/names/merge",
            json={"from_key": "migros zuerich hb", "into_key": "migros m zuerich"},
        )
    ).json()
    assert res["updated"] == 1
    rows = {
        r["key"]: r
        for r in (await auth_client.get("/api/dashboard/names", params={"show": "all"})).json()["rows"]
    }
    assert rows["migros zuerich hb"]["merchant"] == "Migros"

    one = (
        await auth_client.get("/api/dashboard/names/transactions", params={"key": "swisscharge ag zuerich"})
    ).json()
    split = (
        await auth_client.post(
            "/api/dashboard/names/rename",
            json={"transaction_ids": [one[0]["id"]], "merchant_name": "Other Charger"},
        )
    ).json()
    assert split["updated"] == 1
    again = (
        await auth_client.get("/api/dashboard/names/transactions", params={"key": "swisscharge ag zuerich"})
    ).json()
    assert sorted(t["merchant"] for t in again) == ["Other Charger", "Swisscom"]

    trip = await _line(db, uid, bank.id, "FLIGHT KOREAN AIR", "-900", merchant="Korean Air")
    await auth_client.post(
        "/api/dashboard/trips",
        json={
            "name": "T",
            "start_date": "2026-10-01",
            "end_date": "2026-10-06",
            "transaction_ids": [trip.id],
        },
    )
    keys = {
        r["key"]
        for r in (await auth_client.get("/api/dashboard/names", params={"show": "all"})).json()["rows"]
    }
    assert "flight korean air" not in keys


async def test_names_are_private(db, auth_client, user):
    other = await user(email="other-names@example.com")
    await _world(db, other.id)
    body = (await auth_client.get("/api/dashboard/names", params={"show": "all"})).json()
    assert body["rows"] == [] and body["progress"]["rows"] == 0
    theirs = (await db.execute(Transaction.__table__.select().where(Transaction.user_id == other.id))).first()
    res = await auth_client.post(
        "/api/dashboard/names/rename", json={"transaction_ids": [theirs.id], "merchant_name": "Mine now"}
    )
    assert res.status_code == 400  # nothing of theirs is visible, so nothing to rename
    row = await db.get(Transaction, theirs.id)
    assert row.merchant != "Mine now"
