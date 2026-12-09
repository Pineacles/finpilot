"""Subscriptions endpoints: detection from the ledger, the owner's decisions, ownership, limits, audit.

Invented merchants and amounts only."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.audit import AuditLog
from app.models.ledger import Transaction
from app.services import subscriptions as service
from app.services import user_time
from tests.ingest.helpers import make_account

TODAY = dt.date(2026, 12, 9)
URL = "/api/dashboard/subscriptions"


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    async def fake(db, user_id):
        return TODAY

    monkeypatch.setattr(service, "user_today", fake)
    monkeypatch.setattr(user_time, "user_today", fake)


async def _monthly(db, uid, account_id, merchant, amount, months=(9, 10, 11, 12), **kw):
    for m in months:
        db.add(
            Transaction(
                user_id=uid,
                account_id=account_id,
                date=dt.date(2026, m, 3),
                booking_date=dt.date(2026, m, 3),
                amount=Decimal(amount),
                currency="CHF",
                merchant=merchant,
                source="manual",
                **kw,
            )
        )
    await db.flush()


async def test_lists_subscriptions_with_totals(auth_client, db):
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    await _monthly(db, uid, bank.id, "Streamly", "-13.90")
    await _monthly(db, uid, bank.id, "Cloud Backup", "-4.00")
    await _monthly(db, uid, bank.id, "Employer AG", "3000.00")  # income: never listed
    body = (await auth_client.get(URL)).json()
    assert [s["merchant"] for s in body["subscriptions"]] == ["Streamly", "Cloud Backup"]
    first = body["subscriptions"][0]
    assert first["status"] == "suggested" and first["frequency"] == "monthly"
    assert first["monthly_cost"] == 13.9 and first["yearly_cost"] == 166.8
    assert first["next_expected"] == "2027-01-03"
    assert body["totals"] == [{"currency": "CHF", "monthly": 17.9, "yearly": 214.8, "count": 2}]


async def test_transfers_are_not_subscriptions(auth_client, db):
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    await _monthly(db, uid, bank.id, "Own Savings", "-200.00", kind="transfer")
    assert (await auth_client.get(URL)).json()["subscriptions"] == []


async def test_decisions_confirm_ignore_cancel_and_reset(auth_client, db):
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    await _monthly(db, uid, bank.id, "Streamly", "-13.90")
    await _monthly(db, uid, bank.id, "Cloud Backup", "-4.00")

    ok = await auth_client.post(f"{URL}/decision", json={"key": "streamly", "status": "confirmed"})
    assert ok.status_code == 200 and ok.json()["status"] == "confirmed"
    await auth_client.post(f"{URL}/decision", json={"key": "cloud backup", "status": "ignored"})
    body = (await auth_client.get(URL)).json()
    statuses = {s["key"]: s["status"] for s in body["subscriptions"]}
    assert statuses == {"streamly": "confirmed", "cloud backup": "ignored"}
    assert body["totals"][0]["count"] == 1 and body["totals"][0]["monthly"] == 13.9  # ignored is out

    cancelled = await auth_client.post(
        f"{URL}/decision", json={"key": "streamly", "status": "cancelled", "cancelled_on": "2026-11-20"}
    )
    # The December charge came after the cancellation date.
    assert (
        cancelled.json()["charged_after_cancel"] is True and cancelled.json()["cancelled_on"] == "2026-11-20"
    )
    assert (await auth_client.get(URL)).json()["totals"] == []

    await auth_client.post(f"{URL}/decision", json={"key": "streamly", "status": "suggested"})
    again = {s["key"]: s["status"] for s in (await auth_client.get(URL)).json()["subscriptions"]}
    assert again["streamly"] == "suggested"


async def test_cancelled_without_a_date_means_today(auth_client, db):
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    await _monthly(db, uid, bank.id, "Streamly", "-13.90")
    got = (await auth_client.post(f"{URL}/decision", json={"key": "streamly", "status": "cancelled"})).json()
    assert got["cancelled_on"] == TODAY.isoformat() and got["charged_after_cancel"] is False


async def test_unknown_key_and_bad_status(auth_client, db):
    assert (
        await auth_client.post(f"{URL}/decision", json={"key": "nothing", "status": "confirmed"})
    ).status_code == 404
    assert (
        await auth_client.post(f"{URL}/decision", json={"key": "x", "status": "deleted"})
    ).status_code == 422
    assert (
        await auth_client.post(f"{URL}/decision", json={"key": "", "status": "ignored"})
    ).status_code == 422


async def test_a_decision_writes_an_audit_row(auth_client, db):
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    await _monthly(db, uid, bank.id, "Streamly", "-13.90")
    await auth_client.post(f"{URL}/decision", json={"key": "streamly", "status": "ignored"})
    rows = (
        (await db.execute(select(AuditLog).where(AuditLog.action == "subscription.decision"))).scalars().all()
    )
    assert (
        len(rows) == 1
        and rows[0].user_id == uid
        and rows[0].after == {"key": "streamly", "status": "ignored", "cancelled_on": None}
    )


async def test_user_never_sees_or_changes_another_users_subscriptions(auth_client, user, db):
    mine = auth_client.user.id
    stranger = await user()
    s_bank = await make_account(db, stranger.id, name="Stranger Bank")
    await _monthly(db, stranger.id, s_bank.id, "Secret Club", "-77.77")
    my_bank = await make_account(db, mine)
    await _monthly(db, mine, my_bank.id, "Streamly", "-13.90")

    body = (await auth_client.get(URL)).text
    assert "Secret Club" not in body and "77.77" not in body
    # their key is not a subscription of mine: 404, and no state row appears for them
    r = await auth_client.post(f"{URL}/decision", json={"key": "secret club", "status": "ignored"})
    assert r.status_code == 404
    # my decision on a shared name never touches the other user's state
    await _monthly(db, mine, my_bank.id, "Secret Club", "-5.00")
    await auth_client.post(f"{URL}/decision", json={"key": "secret club", "status": "ignored"})
    assert await service.list_subscriptions(db, stranger.id)
    theirs = await service.list_subscriptions(db, stranger.id)
    assert [s.status for s in theirs] == ["suggested"]


async def test_needs_a_session(client, agent_client):
    assert (await client.get(URL)).status_code == 401
    assert (await client.post(f"{URL}/decision", json={"key": "x", "status": "ignored"})).status_code == 401
    key_client = await agent_client("write")
    assert (await key_client.get(URL)).status_code in (401, 403)


async def test_decisions_are_rate_limited(auth_client, db):
    from app.core.ratelimit import limiter

    limiter.enabled = True
    limiter.reset()
    codes = [
        (await auth_client.post(f"{URL}/decision", json={"key": "nothing", "status": "ignored"})).status_code
        for _ in range(32)
    ]
    assert codes[:30] == [404] * 30 and codes[30:] == [429, 429]
