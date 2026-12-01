"""GET /api/dashboard/transactions/{id}: one transaction with its provenance, for the detail sheet."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.models.account import Account
from app.models.ledger import Transaction


async def _txn(db, user_id: str) -> str:
    account = Account(user_id=user_id, name="Bank", kind="bank", currency="CHF")
    db.add(account)
    await db.flush()
    row = Transaction(
        user_id=user_id,
        account_id=account.id,
        date=date(2026, 6, 1),
        merchant="Shop",
        amount=Decimal("-10.00"),
        currency="CHF",
        source="manual",
    )
    db.add(row)
    await db.flush()
    return row.id


async def test_detail_has_provenance(db, auth_client):
    txn_id = await _txn(db, auth_client.user.id)
    resp = await auth_client.get(f"/api/dashboard/transactions/{txn_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == txn_id
    assert body["merchant"] == "Shop"
    assert body["provenance"]["source"] == "manual"
    assert body["provenance"]["notifications"] == []


async def test_detail_of_unknown_id_is_404(auth_client):
    resp = await auth_client.get("/api/dashboard/transactions/00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404


async def _bank_txn(db, user_id: str) -> str:
    account = Account(user_id=user_id, name="Bank", kind="bank", currency="CHF")
    db.add(account)
    await db.flush()
    row = Transaction(
        user_id=user_id,
        account_id=account.id,
        date=date(2026, 6, 1),
        booking_date=date(2026, 6, 3),
        value_date=date(2026, 6, 4),
        merchant="Swisscom",
        merchant_raw="SWISSCHARGE AG",
        description="Kartenzahlung\nSWISSCHARGE AG ZUERICH",
        counterparty_name="SwissCharge AG",
        counterparty_iban="CH9300762011623852957",
        amount=Decimal("-10.00"),
        currency="CHF",
        source="valiant_camt053",
    )
    db.add(row)
    await db.flush()
    return row.id


async def test_detail_shows_what_the_bank_sent(db, auth_client):
    txn_id = await _bank_txn(db, auth_client.user.id)
    body = (await auth_client.get(f"/api/dashboard/transactions/{txn_id}")).json()
    assert body["bank"]["description"] == "Kartenzahlung\nSWISSCHARGE AG ZUERICH"  # line break kept
    assert body["bank"]["merchant_raw"] == "SWISSCHARGE AG"
    assert body["bank"]["counterparty_iban"] == "CH9300762011623852957"
    assert body["bank"]["booking_date"] == "2026-06-03" and body["bank"]["value_date"] == "2026-06-04"
    assert body["bank"]["imported_at"] is None  # no import batch


async def test_bank_text_of_another_users_transaction_is_not_readable(db, auth_client, user):
    other = await user(email="other-bank@example.com")
    txn_id = await _bank_txn(db, other.id)
    assert (await auth_client.get(f"/api/dashboard/transactions/{txn_id}")).status_code == 404
    mine = await _bank_txn(db, auth_client.user.id)
    listed = (await auth_client.get("/api/dashboard/transactions", params={"search": "swisscharge"})).json()
    assert [t["id"] for t in listed] == [mine]  # found by the bank text, never the other user's row
    assert listed[0]["merchant_raw"] == "SWISSCHARGE AG"


async def test_search_matches_description_and_counterparty(db, auth_client):
    uid = auth_client.user.id
    txn_id = await _bank_txn(db, uid)
    for term in ("zuerich", "SwissCharge AG", "swisscom"):
        got = (await auth_client.get("/api/dashboard/transactions", params={"search": term})).json()
        assert [t["id"] for t in got] == [txn_id], term
    assert (await auth_client.get("/api/dashboard/transactions", params={"search": "nomatch"})).json() == []
