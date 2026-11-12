"""Import endpoints: the legacy routes keep their response keys, the new ones report per statement."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

from app.core.config import settings
from app.models.account import Account
from app.models.ledger import ImportBatch, Transaction
from tests.ingest.helpers import camt, entry, make_account, valiant_csv

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
LEGACY_KEYS = {
    "format",
    "imported",
    "skipped",
    "categorized",
    "uncategorized",
    "pruned",
    "total_rows",
    "log",
    "settlements",
}


def xml_upload(data: bytes, name: str = "statement.xml"):
    return {"file": (name, data, "application/xml")}


async def test_legacy_import_keeps_the_old_keys(db, auth_client):
    data = (FIXTURES / "camt053" / "minimal.xml").read_bytes()
    resp = await auth_client.post("/api/import/csv", files=xml_upload(data), data={"use_ai": "false"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) >= LEGACY_KEYS
    assert body["format"] == "camt053"
    assert body["imported"] == 3 and body["skipped"] == 0 and body["total_rows"] == 3
    assert body["settlements"] == []
    assert body["duplicate_file"] is False
    assert any("camt053" in entry["msg"] for entry in body["log"])

    again = await auth_client.post("/api/import/csv", files=xml_upload(data), data={"use_ai": "false"})
    assert again.status_code == 200
    assert again.json()["duplicate_file"] is True
    accounts = (await auth_client.get("/api/dashboard/accounts")).json()
    assert len(accounts) == 1 and accounts[0]["currency"] == "CHF"
    assert Decimal(str(accounts[0]["booked_balance"])) == Decimal(
        "1487.65"
    )  # the statement's closing balance


async def test_legacy_import_statistics_add_up(db, auth_client):
    data = (FIXTURES / "camt053" / "minimal.xml").read_bytes()
    await auth_client.post("/api/import/csv", files=xml_upload(data), data={"use_ai": "false"})
    stats = (await auth_client.get("/api/dashboard/stats/monthly?year=2026&month=3")).json()
    assert Decimal(str(stats["summary"]["income"])) == Decimal("1000.05")
    assert Decimal(str(stats["summary"]["expenses"])) == Decimal("12.40")


async def test_legacy_import_errors_are_400(db, auth_client):
    bad_ext = await auth_client.post("/api/import/csv", files={"file": ("x.txt", b"hello", "text/plain")})
    assert bad_ext.status_code == 400
    garbage = await auth_client.post(
        "/api/import/csv", files={"file": ("x.csv", b"hello, not a bank file", "text/csv")}
    )
    assert garbage.status_code == 400
    assert "Unsupported" in garbage.json()["detail"]
    rejected = camt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening="10.00",
        closing="1.00",
    )
    resp = await auth_client.post("/api/import/csv", files=xml_upload(rejected))
    assert resp.status_code == 400
    assert "does not add up" in resp.json()["detail"]


async def test_new_import_endpoint_reports_each_statement(db, auth_client):
    good = camt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")], start="2026-03-01", end="2026-03-31", opening="10.00"
    )
    resp = await auth_client.post("/api/imports", files=xml_upload(good))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["duplicate_file"] is False and body["connector"] == "valiant_camt053"
    statement = body["statements"][0]
    assert statement["status"] == "committed" and statement["reconciliation"] == "unverified"
    assert statement["rows_inserted"] == 1

    listing = (await auth_client.get("/api/imports")).json()
    assert [b["id"] for b in listing] == [statement["batch_id"]]
    assert listing[0]["reconciliation"] == "unverified" and listing[0]["filename"] == "statement.xml"
    detail = (await auth_client.get(f"/api/imports/{statement['batch_id']}")).json()
    assert detail["report"]["rows_inserted"] == 1
    assert detail["closing_balance"] == 9.0


async def test_import_detail_of_a_foreign_batch_is_404(db, auth_client, user):
    other = await user()
    account = await make_account(db, other.id, name="Theirs")
    batch = ImportBatch(
        user_id=other.id,
        account_id=account.id,
        connector="valiant_camt053",
        filename="x.xml",
        file_sha256="0" * 64,
        size_bytes=1,
        status="committed",
    )
    db.add(batch)
    await db.flush()
    assert (await auth_client.get(f"/api/imports/{batch.id}")).status_code == 404
    assert (await auth_client.get("/api/imports")).json() == []


async def test_new_import_endpoint_with_a_foreign_account_is_404(db, auth_client, user):
    other = await user()
    account = await make_account(db, other.id, name="Theirs")
    good = camt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    resp = await auth_client.post("/api/imports", files=xml_upload(good), data={"account_id": account.id})
    assert resp.status_code == 404
    assert (await db.execute(select(Transaction).where(Transaction.account_id == account.id))).first() is None


async def test_unauthenticated_and_origin_rules(db, client):
    assert (await client.get("/api/imports")).status_code == 401
    assert (await client.get("/api/connectors")).status_code == 401
    assert (await client.get("/api/review")).status_code == 401


async def test_dashboard_imports_do_not_accept_an_agent_key(db, agent_client):
    """An assistant imports through `POST /api/agent/imports` (see tests/api/agent/test_imports.py);
    the dashboard route is session-only."""
    c = await agent_client("write")
    good = camt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    assert (await c.post("/api/imports", files=xml_upload(good))).status_code == 401
    assert (await c.get("/api/imports")).status_code == 401


async def test_connectors_list_hides_disabled_ones(db, auth_client, monkeypatch):
    resp = await auth_client.get("/api/connectors")
    codes = {c["code"] for c in resp.json()}
    assert {"valiant_camt053", "viseca_csv", "generic_csv"} <= codes
    assert next(c for c in resp.json() if c["code"] == "generic_csv")["needs_mapping"] is True
    monkeypatch.setattr(settings, "CONNECTORS_DISABLED", "generic_csv,postfinance_pdf")
    codes = {c["code"] for c in (await auth_client.get("/api/connectors")).json()}
    assert "generic_csv" not in codes and "postfinance_pdf" not in codes and "valiant_camt053" in codes


async def test_review_endpoint_lists_open_items(db, auth_client):
    rejected = camt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening="10.00",
        closing="1.00",
    )
    await auth_client.post("/api/imports", files=xml_upload(rejected))
    body = (await auth_client.get("/api/review")).json()
    assert body["counts"] == {"batch": 1}
    assert body["items"][0]["reason"] == "statement_rejected"


async def test_mapped_import_through_the_legacy_route(db, auth_client):
    account = await make_account(db, auth_client.user.id, name="Cards", iban=None)
    mapping = json.dumps(
        {
            "date_col": "Date",
            "amount_col": "Amount",
            "description_col": "Description",
            "date_format": "%Y-%m-%d",
        }
    )
    data = b"Date;Description;Amount\n2026-03-10;Shop;-5.00\n2026-03-11;Shop;-6.00\n"
    resp = await auth_client.post(
        "/api/import/csv/mapped",
        files={"file": ("m.csv", data, "text/csv")},
        data={
            "account_id": account.id,
            "mapping": mapping,
            "use_ai": "false",
            "save_as_profile_name": "mine",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) >= LEGACY_KEYS and body["imported"] == 2 and body["saved_profile"] == "mine"
    assert body["format"] == "mapped_csv"
    nothing = await auth_client.post(
        "/api/import/csv/mapped",
        files={"file": ("n.csv", b"Date;Description;Amount\n", "text/csv")},
        data={"account_id": account.id, "mapping": mapping},
    )
    assert nothing.status_code == 400 and "No rows matched" in nothing.json()["detail"]
    bad = await auth_client.post(
        "/api/import/csv/mapped",
        files={"file": ("m.csv", data, "text/csv")},
        data={"account_id": account.id, "mapping": "{not json"},
    )
    assert bad.status_code == 400


async def test_preview_still_answers_with_encoding(db, auth_client):
    resp = await auth_client.post(
        "/api/import/csv/preview", files={"file": ("p.csv", b"Date;Amount\n01.02.2026;-5\n", "text/csv")}
    )
    assert resp.status_code == 200
    assert resp.json()["columns"] == ["Date", "Amount"] and resp.json()["encoding"] == "utf-8-sig"


async def test_legacy_import_into_an_explicit_account(db, auth_client):
    account = await make_account(db, auth_client.user.id, name="Bank", iban=None)
    resp = await auth_client.post(
        "/api/import/csv",
        files={"file": ("v.csv", valiant_csv([("10.03.26", "Kiosk", "-1.00")]), "text/csv")},
        data={"account_id": account.id, "use_ai": "false"},
    )
    assert resp.status_code == 200 and resp.json()["format"] == "valiant"
    assert len((await db.execute(select(Transaction).where(Transaction.account_id == account.id))).all()) == 1
    assert (
        await db.execute(select(Account).where(Account.user_id == auth_client.user.id))
    ).scalars().all() == [account]


async def test_session_preview_writes_nothing(db, auth_client):
    data = (FIXTURES / "camt053" / "minimal.xml").read_bytes()
    preview = await auth_client.post("/api/imports/preview", files=xml_upload(data))
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["dry_run"] is True and body["duplicate_file"] is False
    assert body["statements"][0]["would_add"] == 3
    assert (await auth_client.get("/api/dashboard/accounts")).json() == []
    assert (await auth_client.get("/api/imports")).json() == []

    done = await auth_client.post("/api/imports", files=xml_upload(data))
    assert done.status_code == 200
    again = await auth_client.post("/api/imports/preview", files=xml_upload(data))
    assert again.json()["duplicate_file"] is True


async def test_session_preview_needs_a_session(db, client):
    resp = await client.post("/api/imports/preview", files=xml_upload(b"<x/>"))
    assert resp.status_code == 401
