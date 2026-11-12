"""Manual transfers between own accounts: ownership, validation, idempotency, undo, and that the
ledger, month summary and statistics treat them as non-spending."""

import datetime as dt
from decimal import Decimal

from sqlalchemy import func, select

from app.core import clock
from app.models.account import Account
from app.models.audit import AuditLog
from app.models.ledger import Transaction
from app.services import transfers
from app.services.accounts import compute_account_balance
from tests.conftest import TEST_ORIGIN
from tests.ingest.helpers import make_account

TODAY = clock.today().isoformat()


async def two_accounts(db, user_id, **second):
    a = await make_account(db, user_id, name="Main", iban=None)
    b = await make_account(db, user_id, name="Savings", iban=None, **second)
    await db.commit()
    return a, b


def body(a, b, **extra):
    return {"from_account_id": a.id, "to_account_id": b.id, "amount": "150.50", "date": TODAY, **extra}


async def count(db, user_id) -> int:
    return (
        await db.execute(select(func.count()).select_from(Transaction).where(Transaction.user_id == user_id))
    ).scalar_one()


async def test_creates_a_linked_pair(auth_client, db):
    owner = auth_client.user
    a, b = await two_accounts(db, owner.id)
    resp = await auth_client.post("/api/transfers", json=body(a, b, notes="Rent buffer"))
    assert resp.status_code == 201
    out = resp.json()
    assert out["created"] is True
    assert out["out_leg"]["account_id"] == a.id and out["out_leg"]["amount"] == -150.5
    assert out["in_leg"]["account_id"] == b.id and out["in_leg"]["amount"] == 150.5
    assert {out["out_leg"]["kind"], out["in_leg"]["kind"]} == {"transfer"}
    assert out["out_leg"]["status"] == "booked" and out["out_leg"]["notes"] == "Rent buffer"
    assert out["id"] == out["out_leg"]["id"]
    legs = (await db.execute(select(Transaction).where(Transaction.user_id == owner.id))).scalars().all()
    peers = {t.id: t.transfer_peer_id for t in legs}
    assert peers[out["out_leg"]["id"]] == out["in_leg"]["id"]
    assert peers[out["in_leg"]["id"]] == out["out_leg"]["id"]
    await db.refresh(a)
    await db.refresh(b)
    assert await compute_account_balance(db, owner.id, a) == Decimal("-150.50")
    assert await compute_account_balance(db, owner.id, b) == Decimal("150.50")
    audit = (await db.execute(select(AuditLog.action).where(AuditLog.user_id == owner.id))).scalars().all()
    assert "transfer.create" in audit


async def test_never_counts_as_spending_or_income(auth_client, db):
    owner = auth_client.user
    a, b = await two_accounts(db, owner.id)
    assert (await auth_client.post("/api/transfers", json=body(a, b))).status_code == 201
    shop = Transaction(
        user_id=owner.id, account_id=a.id, date=clock.today(), merchant="Shop", amount=Decimal("-20")
    )
    db.add(shop)
    await db.commit()
    stats = (await auth_client.get("/api/dashboard/stats/monthly")).json()
    current = stats["summary"]
    assert Decimal(str(current["expenses"])) == 20 and Decimal(str(current["income"])) == 0
    assert current["txn_count"] == 1  # only the shop row
    month = (await auth_client.get("/api/dashboard/month-summary")).json()
    assert Decimal(str(month["spent"]["total"])) == 20
    ledger = (await auth_client.get("/api/dashboard/transactions?kind=transfer")).json()
    assert len(ledger) == 2


async def test_rejects_bad_requests_and_creates_nothing(auth_client, db):
    owner = auth_client.user
    a, b = await two_accounts(db, owner.id)
    cases = [
        ({**body(a, b), "amount": "0"}, 422),
        ({**body(a, b), "amount": "-5"}, 422),
        ({**body(a, b), "amount": "abc"}, 422),
        ({**body(a, a)}, 400),
        ({**body(a, b), "to_account_id": "not-a-uuid"}, 404),
        ({**body(a, b), "notes": "x" * 1001}, 422),
        ({k: v for k, v in body(a, b).items() if k != "date"}, 422),
    ]
    for payload, status in cases:
        assert (await auth_client.post("/api/transfers", json=payload)).status_code == status, payload
    assert await count(db, owner.id) == 0


async def test_currency_mismatch_is_refused_clearly(auth_client, db):
    owner = auth_client.user
    a = await make_account(db, owner.id, name="Main", iban=None)
    eur = Account(user_id=owner.id, name="Euro", kind="bank", currency="EUR")
    db.add(eur)
    await db.commit()
    resp = await auth_client.post("/api/transfers", json=body(a, eur))
    assert resp.status_code == 400
    assert "CHF" in resp.json()["detail"] and "EUR" in resp.json()["detail"]
    assert await count(db, owner.id) == 0


async def test_only_bank_and_cash_active_accounts(auth_client, db):
    owner = auth_client.user
    a = await make_account(db, owner.id, name="Main", iban=None)
    card = await make_account(db, owner.id, name="Card", kind="card", iban=None, card_last4="1234")
    broker = await make_account(db, owner.id, name="Broker", kind="broker", iban=None)
    cash = await make_account(db, owner.id, name="Wallet", kind="cash", iban=None)
    old = await make_account(db, owner.id, name="Old", iban=None, archived_at=dt.datetime.now(dt.UTC))
    await db.commit()
    for bad in (card, broker, old):
        assert (await auth_client.post("/api/transfers", json=body(a, bad))).status_code == 400
        assert (await auth_client.post("/api/transfers", json=body(bad, a))).status_code == 400
    assert (await auth_client.post("/api/transfers", json=body(a, cash))).status_code == 201


async def test_foreign_account_is_404_and_changes_nothing(auth_client, user, db):
    owner = auth_client.user
    stranger = await user()
    mine = await make_account(db, owner.id, name="Main", iban=None)
    theirs = await make_account(db, stranger.id, name="Theirs", iban=None)
    await db.commit()
    assert (await auth_client.post("/api/transfers", json=body(mine, theirs))).status_code == 404
    assert (await auth_client.post("/api/transfers", json=body(theirs, mine))).status_code == 404
    assert await count(db, owner.id) == 0 and await count(db, stranger.id) == 0


async def test_idempotency_key(auth_client, db):
    owner = auth_client.user
    a, b = await two_accounts(db, owner.id)
    h = {"Idempotency-Key": "move-abc-123"}
    first = await auth_client.post("/api/transfers", json=body(a, b), headers=h)
    again = await auth_client.post("/api/transfers", json=body(a, b), headers=h)
    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["id"] == first.json()["id"] and again.json()["created"] is False
    assert await count(db, owner.id) == 2
    other = await auth_client.post("/api/transfers", json=body(a, b, amount="9.00"), headers=h)
    assert other.status_code == 409
    assert await count(db, owner.id) == 2
    # without a key two identical requests make two transfers
    await auth_client.post("/api/transfers", json=body(a, b))
    await auth_client.post("/api/transfers", json=body(a, b))
    assert await count(db, owner.id) == 6


async def test_idempotency_key_is_validated(auth_client, db):
    a, b = await two_accounts(db, auth_client.user.id)
    bad = await auth_client.post("/api/transfers", json=body(a, b), headers={"Idempotency-Key": "k" * 129})
    assert bad.status_code == 422
    assert await count(db, auth_client.user.id) == 0


async def test_idempotency_key_is_scoped_to_the_user(db, user):
    first, second = await user(), await user()
    a, b = await two_accounts(db, first.id)
    c, d = await two_accounts(db, second.id)
    one = await transfers.create_transfer(
        db, first.id, transfers.TransferInput(a.id, b.id, Decimal("5"), clock.today(), None), "same"
    )
    two = await transfers.create_transfer(
        db, second.id, transfers.TransferInput(c.id, d.id, Decimal("5"), clock.today(), None), "same"
    )
    assert one.created and two.created and one.id != two.id


async def test_delete_removes_both_legs(auth_client, db):
    owner = auth_client.user
    a, b = await two_accounts(db, owner.id)
    made = (
        await auth_client.post("/api/transfers", json=body(a, b), headers={"Idempotency-Key": "k1"})
    ).json()
    assert (await auth_client.delete(f"/api/transfers/{made['id']}")).status_code == 204
    assert await count(db, owner.id) == 0
    await db.refresh(a)
    assert await compute_account_balance(db, owner.id, a) == 0
    assert (await auth_client.delete(f"/api/transfers/{made['id']}")).status_code == 404
    audit = (await db.execute(select(AuditLog.action).where(AuditLog.user_id == owner.id))).scalars().all()
    assert "transfer.delete" in audit
    # the key is free again after the undo
    assert (
        await auth_client.post("/api/transfers", json=body(a, b), headers={"Idempotency-Key": "k1"})
    ).status_code == 201


async def test_delete_ownership_and_kind(auth_client, user, db):
    owner = auth_client.user
    stranger = await user()
    mine = await make_account(db, owner.id, name="Main", iban=None)
    ordinary = Transaction(
        user_id=owner.id,
        account_id=mine.id,
        date=clock.today(),
        merchant="Shop",
        amount=Decimal("-5"),
        source="manual",
    )
    db.add(ordinary)
    await db.commit()
    # a regular row is not a transfer
    assert (await auth_client.delete(f"/api/transfers/{ordinary.id}")).status_code == 404
    # another user's transfer is not reachable
    c, d = await two_accounts(db, stranger.id)
    t = await transfers.create_transfer(
        db, stranger.id, transfers.TransferInput(c.id, d.id, Decimal("5"), clock.today(), None)
    )
    await db.commit()
    assert (await auth_client.delete(f"/api/transfers/{t.id}")).status_code == 404
    assert (await auth_client.delete("/api/transfers/not-a-uuid")).status_code == 404
    assert await count(db, stranger.id) == 2 and await count(db, owner.id) == 1


async def test_session_cookie_and_origin_required(auth_client, client):
    payload = {"from_account_id": "x", "to_account_id": "y", "amount": "1", "date": TODAY}
    assert (
        await client.post("/api/transfers", json=payload, headers={"Origin": TEST_ORIGIN})
    ).status_code == 401
    assert (await client.delete("/api/transfers/x", headers={"Origin": TEST_ORIGIN})).status_code == 401
    foreign = {"Origin": "https://evil.example"}
    assert (await auth_client.post("/api/transfers", json=payload, headers=foreign)).status_code == 403
    assert (await auth_client.delete("/api/transfers/x", headers=foreign)).status_code == 403
    auth_client.headers.pop("Origin")
    assert (await auth_client.post("/api/transfers", json=payload)).status_code == 403


async def test_agent_key_cannot_use_the_route(agent_client):
    c = await agent_client("write")
    payload = {"from_account_id": "x", "to_account_id": "y", "amount": "1", "date": TODAY}
    assert (await c.post("/api/transfers", json=payload)).status_code == 401
