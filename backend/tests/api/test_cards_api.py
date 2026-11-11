"""Card bill endpoints and the account fields that show what is owed on a card."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.models.ledger import CardStatement
from tests.ingest.helpers import make_account
from tests.ingest.test_settle import BILL_FEB, FEB, bank_file, import_bank, import_card


def _amount(value: object) -> Decimal:
    return Decimal(str(value))


async def _world(db, user_id, *, settlement: bool = True):
    bank = await make_account(db, user_id, name="Main bank")
    card = await make_account(
        db,
        user_id,
        name="Example card",
        kind="card",
        iban=None,
        institution="viseca",
        settlement_account_id=bank.id if settlement else None,
    )
    return bank, card


async def test_statements_list_resolve_and_owed(db, auth_client):
    user_id = auth_client.user.id
    bank, card = await _world(db, user_id)
    await import_card(db, user_id, card, FEB[:2])
    await import_bank(db, user_id, bank_file(BILL_FEB))

    listed = await auth_client.get(f"/api/cards/{card.id}/statements")
    assert listed.status_code == 200
    [bill] = listed.json()
    assert bill["status"] == "mismatch" and _amount(bill["amount_due"]) == Decimal("175.50")
    assert _amount(bill["difference"]) == Decimal("25.50")
    assert bill["explanation"]["cause"] == "card_csv_incomplete"
    assert bill["bill_date"] == date(2026, 3, 5).isoformat()

    review = (await auth_client.get("/api/review")).json()
    assert review["counts"]["card_statement"] == 1

    accounts = (await auth_client.get("/api/dashboard/accounts")).json()
    row = next(a for a in accounts if a["id"] == card.id)
    assert _amount(row["owed"]) == Decimal("-25.50") and _amount(row["owed_pending"]) == 0
    assert row["settlement_account_id"] == bank.id

    resolved = await auth_client.post(f"/api/cards/statements/{bill['id']}/resolve")
    assert resolved.status_code == 200 and resolved.json()["status"] == "manual"
    again = await auth_client.post(f"/api/cards/statements/{bill['id']}/resolve")
    assert again.status_code == 400  # nothing left to resolve
    assert (await auth_client.get("/api/review")).json()["counts"].get("card_statement", 0) == 0


async def test_configure_settlement_account_and_patterns(db, auth_client):
    user_id = auth_client.user.id
    bank, card = await _world(db, user_id, settlement=False)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    assert not (await db.execute(select(CardStatement))).scalars().all()

    resp = await auth_client.put(f"/api/cards/{card.id}/settlement", json={"settlement_account_id": bank.id})
    assert resp.status_code == 200 and resp.json()["settlement_account_id"] == bank.id
    [bill] = (await auth_client.get(f"/api/cards/{card.id}/statements")).json()
    assert bill["status"] == "matched"

    resp = await auth_client.put(
        f"/api/cards/{card.id}/settlement",
        json={"patterns": [" Other Issuer "], "counterparty_ibans": ["ch93 0076 2011 6238 5295 7"]},
    )
    assert resp.json()["settlement_patterns"] == ["other issuer"]
    assert resp.json()["counterparty_ibans"] == ["CH9300762011623852957"]
    assert resp.json()["settlement_account_id"] == bank.id  # left out: unchanged

    patched = await auth_client.patch(
        f"/api/dashboard/accounts/{card.id}/settlement-patterns", json={"patterns": []}
    )
    assert patched.status_code == 200 and patched.json()["settlement_patterns"] is None
    assert patched.json()["counterparty_ibans"] == ["CH9300762011623852957"]

    cards = (await auth_client.get("/api/dashboard/accounts/credit-cards")).json()
    assert cards[0]["settlement_account_id"] == bank.id


async def test_settlement_account_must_be_an_own_bank_account(db, auth_client, user):
    other = await user()
    foreign_bank, _ = await _world(db, other.id)
    bank, card = await _world(db, auth_client.user.id, settlement=False)
    card_two = await make_account(db, auth_client.user.id, name="Card two", kind="card", iban=None)
    assert (
        await auth_client.put(
            f"/api/cards/{card.id}/settlement", json={"settlement_account_id": foreign_bank.id}
        )
    ).status_code == 404
    assert (
        await auth_client.put(f"/api/cards/{card.id}/settlement", json={"settlement_account_id": card_two.id})
    ).status_code == 400
    assert (await auth_client.put(f"/api/cards/{bank.id}/settlement", json={})).status_code == 400


async def test_foreign_card_and_statement_are_404(db, auth_client, user):
    other = await user()
    bank, card = await _world(db, other.id)
    await import_card(db, other.id, card, FEB)
    await import_bank(db, other.id, bank_file(BILL_FEB))
    [bill] = (
        (await db.execute(select(CardStatement).where(CardStatement.user_id == other.id))).scalars().all()
    )
    assert (await auth_client.get(f"/api/cards/{card.id}/statements")).status_code == 404
    assert (await auth_client.post(f"/api/cards/statements/{bill.id}/resolve")).status_code == 404
    assert (await auth_client.put(f"/api/cards/{card.id}/settlement", json={})).status_code == 404
    assert (await auth_client.get("/api/review")).json()["counts"].get("card_statement", 0) == 0


async def test_cashflow_and_recurring_ignore_the_bill(db, auth_client):
    user_id = auth_client.user.id
    bank, card = await _world(db, user_id)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    flow = (await auth_client.get("/api/dashboard/cashflow?months=24")).json()
    by_month = {m["month"]: m for m in flow}
    assert _amount(by_month["2026-02"]["expenses"]) == Decimal("175.50")
    assert "2026-03" not in by_month or _amount(by_month["2026-03"]["expenses"]) == 0
