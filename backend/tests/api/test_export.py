"""Data export: the CSV of the filtered transactions and the ZIP of everything a user owns.

Invented names and amounts only. The cases that matter: a user never gets another user's rows,
the session is required, nothing secret is in the archive, and a spreadsheet formula in a bank text
is defanged."""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import zipfile
from decimal import Decimal

import httpx
from sqlalchemy import select

from app.models.audit import AuditLog
from app.models.categorization import Category
from app.models.ledger import Transaction
from app.models.settings import UserSetting
from app.services import export
from tests.ingest.helpers import make_account


async def _txn(
    db, uid, account, day, amount, merchant, *, category=None, notes=None, source="manual", status="booked"
):
    row = Transaction(
        user_id=uid,
        account_id=account.id,
        status=status,
        date=day,
        amount=Decimal(amount),
        currency="CHF",
        merchant=merchant,
        description=f"{merchant} purchase",
        source=source,
        category_id=category.id if category else None,
        notes=notes,
    )
    if status == "booked":
        row.booking_date = day
    else:
        row.pending_expires_at = dt.datetime(2099, 1, 1, tzinfo=dt.UTC)
    db.add(row)
    await db.flush()
    return row


async def _owner_world(db, uid):
    bank = await make_account(db, uid, name="Everyday")
    cafe = Category(user_id=uid, name="Cafes", type="expense")
    db.add(cafe)
    await db.flush()
    await _txn(db, uid, bank, dt.date(2026, 1, 5), "-4.50", "Corner Cafe", category=cafe, notes="with Ana")
    await _txn(db, uid, bank, dt.date(2026, 2, 7), "-120.00", "Hardware Hall")
    await _txn(db, uid, bank, dt.date(2026, 3, 1), "2500.00", "Employer AG")
    return bank, cafe


def _rows(response: httpx.Response) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))


async def test_csv_has_documented_columns_and_values(auth_client, db) -> None:
    uid = auth_client.user.id
    await _owner_world(db, uid)
    response = await auth_client.get("/api/export/transactions.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"].startswith('attachment; filename="finpilot-transactions-')
    assert response.headers["cache-control"] == "no-store"
    assert not response.content.startswith(b"\xef\xbb\xbf")
    rows = _rows(response)
    assert list(rows[0].keys()) == list(export.CSV_COLUMNS)
    assert [r["date"] for r in rows] == ["2026-01-05", "2026-02-07", "2026-03-01"]
    first = rows[0]
    assert first["amount"] == "-4.50"
    assert first["currency"] == "CHF"
    assert first["account"] == "Everyday"
    assert first["category"] == "Cafes"
    assert first["booking_date"] == "2026-01-05"
    assert first["notes"] == "with Ana"
    assert first["status"] == "booked"


async def test_csv_bom_option_and_filters(auth_client, db) -> None:
    uid = auth_client.user.id
    bank, cafe = await _owner_world(db, uid)
    other = await make_account(db, uid, name="Savings", iban=None)
    await _txn(db, uid, other, dt.date(2026, 2, 20), "-9.00", "Kiosk")

    plain = await auth_client.get("/api/export/transactions.csv", params={"bom": "true"})
    assert plain.content.startswith(b"\xef\xbb\xbfid,date,")

    by_range = _rows(
        await auth_client.get(
            "/api/export/transactions.csv", params={"from_date": "2026-02-01", "to_date": "2026-02-28"}
        )
    )
    assert {r["merchant"] for r in by_range} == {"Hardware Hall", "Kiosk"}
    by_account = _rows(await auth_client.get("/api/export/transactions.csv", params={"account_id": other.id}))
    assert [r["merchant"] for r in by_account] == ["Kiosk"]
    by_category = _rows(
        await auth_client.get("/api/export/transactions.csv", params={"category_id": cafe.id})
    )
    assert [r["merchant"] for r in by_category] == ["Corner Cafe"]


async def test_csv_defangs_spreadsheet_formulas(auth_client, db) -> None:
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Everyday")
    await _txn(
        db, uid, bank, dt.date(2026, 4, 1), "-1.00", '=HYPERLINK("http://example.test")', notes="@SUM(A1)"
    )
    row = _rows(await auth_client.get("/api/export/transactions.csv"))[0]
    assert row["merchant"].startswith("'=")
    assert row["notes"] == "'@SUM(A1)"
    assert row["amount"] == "-1.00"  # numbers stay numbers


async def test_user_never_gets_another_users_rows(auth_client, user, db) -> None:
    mine = auth_client.user.id
    await _owner_world(db, mine)
    stranger = await user()
    s_bank = await make_account(db, stranger.id, name="Stranger Bank")
    s_cat = Category(user_id=stranger.id, name="Secret Hobby", type="expense")
    db.add(s_cat)
    await db.flush()
    await _txn(db, stranger.id, s_bank, dt.date(2026, 1, 6), "-77.77", "Stranger Shop", category=s_cat)

    csv_all = await auth_client.get("/api/export/transactions.csv")
    assert "Stranger" not in csv_all.text and "77.77" not in csv_all.text
    # asking for the other user's account or category by id yields nothing, not their rows
    for params in ({"account_id": s_bank.id}, {"category_id": s_cat.id}):
        assert _rows(await auth_client.get("/api/export/transactions.csv", params=params)) == []

    archive = await auth_client.get("/api/export/all.zip")
    assert archive.status_code == 200
    with zipfile.ZipFile(io.BytesIO(archive.content)) as zf:
        everything = "".join(zf.read(n).decode() for n in zf.namelist())
    assert "Stranger" not in everything and "Secret Hobby" not in everything and "77.77" not in everything


async def test_export_needs_a_session(client, db, agent_client) -> None:
    for path in ("/api/export/transactions.csv", "/api/export/all.zip"):
        assert (await client.get(path)).status_code == 401
    # an agent key is not a session
    agent = await agent_client("write")
    for path in ("/api/export/transactions.csv", "/api/export/all.zip"):
        assert (await agent.get(path)).status_code == 401


async def test_zip_contains_manifest_counts_and_no_secrets(auth_client, db) -> None:
    uid = auth_client.user.id
    bank, _cafe = await _owner_world(db, uid)
    await _txn(
        db, uid, bank, dt.date(2026, 3, 2), "-30.00", "Card bill stand-in", source="derived", status="pending"
    )
    db.add_all(
        [
            UserSetting(user_id=uid, key="display_currency", value="CHF", is_secret=False),
            UserSetting(user_id=uid, key="ai_api_key", value="gAAAA-not-a-real-key", is_secret=True),
            UserSetting(user_id=uid, key="mail_password", value="hunter2-example", is_secret=False),
        ]
    )
    await db.flush()
    response = await auth_client.get("/api/export/all.zip")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"].startswith('attachment; filename="finpilot-export-')
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        assert zf.testzip() is None
        names = set(zf.namelist())
        assert {
            "manifest.json",
            "accounts.json",
            "transactions.json",
            "categories.json",
            "rules.json",
            "settings.json",
        } <= names
        manifest = json.loads(zf.read("manifest.json"))
        transactions = json.loads(zf.read("transactions.json"))
        settings_rows = json.loads(zf.read("settings.json"))
        text = "".join(zf.read(n).decode() for n in names)
    assert manifest["schema_version"] == export.SCHEMA_VERSION
    assert manifest["counts"]["transactions.json"] == len(transactions) == 4
    assert manifest["counts"]["accounts.json"] == 1
    assert dt.datetime.fromisoformat(manifest["created_at"]).tzinfo is not None
    derived = [t for t in transactions if t["derived"]]
    assert [t["merchant"] for t in derived] == ["Card bill stand-in"]
    assert all(t["derived"] is False for t in transactions if t["source"] != "derived")
    assert transactions[0]["amount"] == "-4.50"  # a decimal string, exact
    keys = {s["key"] for s in settings_rows}
    assert "display_currency" in keys and "ai_api_key" not in keys and "mail_password" not in keys
    assert "gAAAA" not in text and "hunter2" not in text
    user_row = auth_client.user
    assert user_row.password_hash not in text
    assert "password_hash" not in text


async def test_exports_leave_an_audit_row(auth_client, db) -> None:
    uid = auth_client.user.id
    await _owner_world(db, uid)
    await auth_client.get("/api/export/transactions.csv", params={"from_date": "2026-01-01"})
    await auth_client.get("/api/export/all.zip")
    rows = (
        (await db.execute(select(AuditLog).where(AuditLog.user_id == uid).order_by(AuditLog.id)))
        .scalars()
        .all()
    )
    actions = [r.action for r in rows if r.action.startswith("export.")]
    assert actions == ["export.transactions_csv", "export.account_zip"]
    assert rows[-2].after == {"filters": {"from_date": "2026-01-01"}}


async def test_export_is_rate_limited(auth_client, db) -> None:
    from app.core.ratelimit import limiter

    limiter.enabled = True
    limiter.reset()
    codes = [(await auth_client.get("/api/export/all.zip")).status_code for _ in range(8)]
    assert codes[:6] == [200] * 6
    assert codes[6:] == [429, 429]
