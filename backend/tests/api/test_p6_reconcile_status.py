"""Statement check status per account: read from what reconcile and the card bills already store."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from app.models.ledger import ImportBatch
from tests.ingest.helpers import make_account
from tests.ingest.test_settle import BILL_FEB, FEB, bank_file, import_bank, import_card

URL = "/api/dashboard/accounts/reconcile-status"


def d(value: object) -> Decimal:
    return Decimal(str(value))


async def _batch(db, user_id, account_id, n, *, reconciliation, closing="1000", diff=None, **kw):
    row = ImportBatch(
        user_id=user_id,
        account_id=account_id,
        connector="valiant_camt053",
        filename=f"statement-{n}.xml",
        file_sha256=f"{n:064d}",
        size_bytes=10,
        status=kw.pop("status", "committed"),
        period_start=dt.date(2026, n, 1),
        period_end=dt.date(2026, n, 28),
        opening_balance=Decimal("0"),
        closing_balance=Decimal(closing),
        reconciliation=reconciliation,
        reconciliation_diff=Decimal(diff) if diff is not None else None,
        **kw,
    )
    db.add(row)
    await db.flush()
    return row


async def test_bank_statements_report_their_stored_status(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank", reconciled_through=dt.date(2026, 2, 28))
    await _batch(db, uid, bank.id, 1, reconciliation="balanced")
    await _batch(db, uid, bank.id, 2, reconciliation="balanced", closing="2000")
    await _batch(db, uid, bank.id, 4, reconciliation="gap", closing="4000")
    await _batch(db, uid, bank.id, 5, reconciliation="mismatch", closing="5000", diff="12.50")
    await _batch(db, uid, bank.id, 6, reconciliation="not_applicable", closing="6000")
    await _batch(db, uid, bank.id, 3, reconciliation="mismatch", status="failed")  # not imported: ignored

    [row] = (await auth_client.get(URL)).json()
    assert row["account_id"] == bank.id and row["kind"] == "bank" and row["currency"] == "CHF"
    assert row["status"] == "mismatch"  # the worst of its statements
    assert row["reconciled_through"] == "2026-02-28" and row["statement_count"] == 5
    assert [s["status"] for s in row["statements"]] == [
        "unverified",
        "mismatch",
        "gap",
        "balanced",
        "balanced",
    ]
    mismatch = row["statements"][1]
    assert d(mismatch["statement_total"]) == 5000 and d(mismatch["difference"]) == Decimal("12.50")
    assert mismatch["source"] == "statement" and mismatch["label"] == "statement-5.xml"
    assert row["statements"][3]["difference"] is None

    limited = (await auth_client.get(URL, params={"limit": 2})).json()[0]
    assert len(limited["statements"]) == 2 and limited["statement_count"] == 5


async def test_accepted_difference_counts_as_balanced_and_says_so(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    await _batch(
        db,
        uid,
        bank.id,
        1,
        reconciliation="balanced",
        adjustment_amount=Decimal("3.00"),
        adjustment_reason="Bank fee not in the file",
    )
    [row] = (await auth_client.get(URL)).json()
    assert row["status"] == "balanced"
    [check] = row["statements"]
    assert check["accepted"] is True and check["reason"] == "Bank fee not in the file"


async def test_account_without_statements_is_unverified(db, auth_client):
    uid = auth_client.user.id
    await make_account(db, uid, name="Empty")
    await make_account(db, uid, name="Depot", kind="broker", iban=None)  # no statements: not listed
    rows = (await auth_client.get(URL)).json()
    assert [(r["name"], r["status"], r["statement_count"]) for r in rows] == [("Empty", "unverified", 0)]


async def test_card_bills_map_matched_mismatch_and_accepted(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Main bank")
    card = await make_account(
        db, uid, name="Card", kind="card", iban=None, institution="viseca", settlement_account_id=bank.id
    )
    await import_card(db, uid, card, FEB[:2])
    await import_bank(db, uid, bank_file(BILL_FEB))

    rows = {r["name"]: r for r in (await auth_client.get(URL)).json()}
    assert rows["Card"]["status"] == "mismatch" and rows["Card"]["kind"] == "card"
    [bill] = rows["Card"]["statements"]
    assert bill["source"] == "card_bill" and d(bill["statement_total"]) == Decimal("175.50")
    assert d(bill["difference"]) == Decimal("25.50") and bill["accepted"] is False

    [listed] = (await auth_client.get(f"/api/cards/{card.id}/statements")).json()
    assert (await auth_client.post(f"/api/cards/statements/{listed['id']}/resolve")).status_code == 200
    card_row = next(r for r in (await auth_client.get(URL)).json() if r["name"] == "Card")
    assert card_row["status"] == "balanced"
    [accepted] = card_row["statements"]
    assert accepted["accepted"] is True and d(accepted["difference"]) == Decimal("25.50")


async def test_matched_bill_is_balanced(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Main bank")
    card = await make_account(
        db, uid, name="Card", kind="card", iban=None, institution="viseca", settlement_account_id=bank.id
    )
    await import_card(db, uid, card, FEB)
    await import_bank(db, uid, bank_file(BILL_FEB))
    card_row = next(r for r in (await auth_client.get(URL)).json() if r["name"] == "Card")
    assert card_row["status"] == "balanced" and card_row["statements"][0]["difference"] is None


async def test_reconcile_status_is_per_user_and_needs_login(db, auth_client, client, user):
    other = await user(email="other@example.com")
    acct = await make_account(db, other.id, name="Theirs")
    await _batch(db, other.id, acct.id, 1, reconciliation="mismatch", diff="1")
    assert (await auth_client.get(URL)).json() == []
    assert (await client.get(URL)).status_code == 401
