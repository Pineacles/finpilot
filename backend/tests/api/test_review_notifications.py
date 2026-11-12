"""Review actions for unparsed and unrouted notifications over HTTP (ownership checked)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import select

from app.connectors.base import LiveEvent
from app.ingest import live
from app.models.account import Account
from app.models.enums import ActorKind
from app.models.ledger import Notification, Transaction
from app.services.actor import Actor

AT = dt.datetime(2026, 3, 5, 9, 0, tzinfo=dt.UTC)


def unrouted_event() -> LiveEvent:
    return LiveEvent(
        source="valiant_mail", external_id="<r-1>", event_at=AT, amount=Decimal("-30.02"), currency="CHF",
        merchant_raw=None, card_last4=None, account_label="elsewhere", balance_after=None,
    )  # fmt: skip


async def setup(db, owner_id) -> tuple[Account, Account, Notification]:
    one = Account(user_id=owner_id, name="One", kind="bank", currency="CHF", external_label="one")
    two = Account(user_id=owner_id, name="Two", kind="bank", currency="CHF", external_label="two")
    db.add_all([one, two])
    await db.flush()
    note = await live.ingest_live_event(db, Actor(kind=ActorKind.INGEST, user_id=owner_id), unrouted_event())
    return one, two, note


async def test_queue_lists_the_notification_with_actions(db, auth_client):
    await setup(db, auth_client.user.id)
    queue = (await auth_client.get("/api/review")).json()
    item = next(i for i in queue["items"] if i["kind"] == "notification")
    assert item["reason"] == "unrouted"
    assert item["actions"] == ["assign_account", "reparse", "dismiss"]
    assert item["detail"]["amount"] == "-30.02"


async def test_assign_over_http(db, auth_client):
    one, _two, note = await setup(db, auth_client.user.id)
    response = await auth_client.post(
        f"/api/review/notifications/{note.id}/assign", json={"account_id": one.id}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "pending_created"
    (row,) = (await db.execute(select(Transaction))).scalars().all()
    assert row.account_id == one.id


async def test_foreign_ids_are_404(db, auth_client, agent_client):
    one, _two, note = await setup(db, auth_client.user.id)
    other = await agent_client("write")  # someone else's assistant (a key never reaches /api/review)
    mine = await other.get("/api/agent/review")
    assert [i for i in mine.json()["items"] if i["kind"] == "notification"] == []
    for action in ("dismiss", "assign_account"):
        resolved = await other.post(
            f"/api/agent/review/{note.id}/resolve",
            json={"kind": "notification", "action": action, "account_id": one.id},
        )
        assert resolved.status_code == 404
    assert (await other.post(f"/api/review/notifications/{note.id}/dismiss")).status_code == 401
    # and my own account id is not usable by someone else's notification
    theirs = Account(user_id=other.user.id, name="Theirs", kind="bank", currency="CHF")
    db.add(theirs)
    await db.flush()
    assert (
        await auth_client.post(f"/api/review/notifications/{note.id}/assign", json={"account_id": theirs.id})
    ).status_code == 404


async def test_dismiss_over_http(db, auth_client):
    _one, _two, note = await setup(db, auth_client.user.id)
    response = await auth_client.post(f"/api/review/notifications/{note.id}/dismiss")
    assert response.status_code == 200 and response.json()["status"] == "ignored"
    queue = (await auth_client.get("/api/review")).json()
    assert [i for i in queue["items"] if i["kind"] == "notification"] == []


async def test_reparse_endpoints_report_counts(db, auth_client):
    from app.connectors.base import PushPayload

    owner = auth_client.user.id
    db.add(Account(user_id=owner, name="Card", kind="card", currency="CHF", card_last4="1111"))
    await db.flush()
    payload = PushPayload(
        source="viseca_push", app="a", title="", text="Unbekannter Text", posted_at=AT, event_id="p1"
    )
    result = await live.ingest_push(db, Actor(kind=ActorKind.INGEST, user_id=owner), payload)
    one = await auth_client.post(f"/api/review/notifications/{result.notification.id}/reparse")
    assert one.status_code == 200 and one.json()["status"] == "unparsed"
    everything = await auth_client.post("/api/review/notifications/reparse")
    assert everything.json() == {"checked": 1, "resolved": 0, "still_unparsed": 1, "unreadable": 0}
