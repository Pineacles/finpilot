"""Adding a bank or cash account by hand (the first-run guide). Invented names and numbers."""

from __future__ import annotations

from sqlalchemy import select

from app.models.account import Account
from app.models.audit import AuditLog
from tests.services.test_qr_bill import IBAN

URL = "/api/dashboard/accounts"


async def test_create_a_bank_account_with_an_opening_balance(auth_client, db):
    r = await auth_client.post(URL, json={"name": "Everyday", "kind": "bank", "opening_balance": "1250.50"})
    assert r.status_code == 201
    body = r.json()
    assert (body["name"], body["type"], body["currency"], body["balance"]) == (
        "Everyday",
        "bank",
        "CHF",
        1250.5,
    )
    assert [a["name"] for a in (await auth_client.get(URL)).json()] == ["Everyday"]
    row = (await db.execute(select(Account).where(Account.id == body["id"]))).scalar_one()
    assert row.opening_balance_source == "manual" and row.user_id == auth_client.user.id


async def test_cash_account_in_another_currency_and_an_iban(auth_client):
    r = await auth_client.post(URL, json={"name": "Wallet", "kind": "cash", "currency": "eur"})
    assert r.status_code == 201 and r.json()["currency"] == "EUR" and r.json()["balance"] == 0
    spaced = " ".join([IBAN[i : i + 4] for i in range(0, len(IBAN), 4)]).lower()
    assert (await auth_client.post(URL, json={"name": "Salary account", "iban": spaced})).status_code == 201


async def test_bad_input_is_refused(auth_client):
    assert (await auth_client.post(URL, json={"name": "A", "kind": "card"})).status_code == 422
    assert (await auth_client.post(URL, json={"name": "A", "kind": "broker"})).status_code == 422
    assert (await auth_client.post(URL, json={"name": ""})).status_code == 422
    assert (await auth_client.post(URL, json={"name": "   "})).status_code == 422
    assert (await auth_client.post(URL, json={"name": "A", "currency": "ZZZ"})).status_code == 422
    bad = await auth_client.post(URL, json={"name": "A", "iban": "CH0000000000000000001"})
    assert bad.status_code == 422 and "IBAN" in bad.json()["detail"]
    assert (await auth_client.post(URL, json={"name": "A", "opening_balance": "abc"})).status_code == 422
    assert (await auth_client.get(URL)).json() == []


async def test_duplicate_name_or_iban_is_a_conflict_and_leaves_the_session_usable(auth_client):
    assert (await auth_client.post(URL, json={"name": "Everyday", "iban": IBAN})).status_code == 201
    assert (await auth_client.post(URL, json={"name": "Everyday"})).status_code == 409
    assert (await auth_client.post(URL, json={"name": "Other", "iban": IBAN})).status_code == 409
    assert (await auth_client.post(URL, json={"name": "Third"})).status_code == 201
    assert len((await auth_client.get(URL)).json()) == 2


async def test_same_name_and_iban_can_exist_for_two_users(auth_client, user, db):
    stranger = await user()
    db.add(Account(user_id=stranger.id, name="Everyday", kind="bank", currency="CHF", iban=IBAN))
    await db.flush()
    assert (await auth_client.post(URL, json={"name": "Everyday", "iban": IBAN})).status_code == 201
    names = [a["name"] for a in (await auth_client.get(URL)).json()]
    assert names == ["Everyday"]


async def test_creation_is_audited_without_the_iban(auth_client, db):
    await auth_client.post(URL, json={"name": "Everyday", "iban": IBAN})
    rows = (await db.execute(select(AuditLog).where(AuditLog.action == "account.created"))).scalars().all()
    assert len(rows) == 1 and rows[0].user_id == auth_client.user.id
    assert rows[0].after == {"kind": "bank", "currency": "CHF", "has_iban": True}
    assert IBAN not in str(rows[0].after)


async def test_needs_a_session_and_is_rate_limited(client, auth_client):
    from app.core.ratelimit import limiter

    assert (await client.post(URL, json={"name": "A"})).status_code == 401
    limiter.enabled = True
    limiter.reset()
    codes = [(await auth_client.post(URL, json={"name": f"Account {i}"})).status_code for i in range(22)]
    assert codes[:20] == [201] * 20 and codes[20:] == [429, 429]
