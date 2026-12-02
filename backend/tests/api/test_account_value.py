"""POST /api/dashboard/accounts/{id}/value: the owner states what a pension account is worth."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.models.account import Account
from app.models.ledger import Transaction
from app.services import investments

IBAN = "CH9300762011623852957"  # made-up


async def _pension(db, user_id: str) -> str:
    bank = Account(user_id=user_id, name="Bank", kind="bank", currency="CHF")
    db.add(bank)
    await db.flush()
    d = date(2026, 9, 9)
    db.add(Transaction(user_id=user_id, account_id=bank.id, date=d, booking_date=d, status="booked",
                       merchant="Pension", amount=Decimal("-1000"), currency="CHF", counterparty_iban=IBAN))  # fmt: skip
    await db.flush()
    link = await investments.link_account(db, user_id, name="Pension", kind="broker", iban=IBAN)
    return link.account_id


async def _row(client, account_id: str) -> dict:
    rows = (await client.get("/api/dashboard/accounts")).json()
    return next(r for r in rows if r["id"] == account_id)


async def test_entering_a_value_shows_gain_and_return(db, auth_client):
    acct = await _pension(db, auth_client.user.id)
    before = (await _row(auth_client, acct))["held"]
    assert before["basis"] == "paid_in" and before["gain"] is None and before["paid_in"] == 1000

    resp = await auth_client.post(f"/api/dashboard/accounts/{acct}/value", json={"value": 1100})
    assert resp.status_code == 200, resp.text
    row = await _row(auth_client, acct)
    assert row["balance"] == 1100
    assert row["held"]["basis"] == "entered"
    assert row["held"]["gain"] == 100 and row["held"]["return_pct"] == 10.0


async def test_a_dated_value_and_a_negative_value(db, auth_client):
    acct = await _pension(db, auth_client.user.id)
    ok = await auth_client.post(
        f"/api/dashboard/accounts/{acct}/value", json={"value": 900, "date": "2026-10-01"}
    )
    assert ok.status_code == 200
    bad = await auth_client.post(f"/api/dashboard/accounts/{acct}/value", json={"value": -1})
    assert bad.status_code == 400
    future = await auth_client.post(
        f"/api/dashboard/accounts/{acct}/value", json={"value": 5, "date": "2999-01-01"}
    )
    assert future.status_code == 422


async def test_another_user_cannot_write_the_value(db, auth_client, user):
    other = await user()
    acct = await _pension(db, other.id)
    resp = await auth_client.post(f"/api/dashboard/accounts/{acct}/value", json={"value": 1})
    assert resp.status_code == 404
    assert (await _row_for(db, other.id, acct)) == 1000


async def _row_for(db, user_id: str, acct: str) -> Decimal:
    from app.services import paid_in

    track = (await paid_in.tracks(db, user_id))[acct]
    return track.value_on(date(2026, 12, 1))


async def test_a_plain_bank_account_takes_no_value(db, auth_client):
    bank = Account(user_id=auth_client.user.id, name="Bank", kind="bank", currency="CHF")
    db.add(bank)
    await db.flush()
    resp = await auth_client.post(f"/api/dashboard/accounts/{bank.id}/value", json={"value": 5})
    assert resp.status_code in (400, 422)
