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
