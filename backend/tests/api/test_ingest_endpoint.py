"""POST /api/ingest/notifications: keys, source binding, limits, idempotency (synthetic texts only)."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal

from sqlalchemy import func, select

from app.core import clock
from app.core.ratelimit import limiter
from app.models.account import Account
from app.models.audit import AuditLog
from app.models.ledger import Notification, Transaction

URL = "/api/ingest/notifications"
JSON = {"Content-Type": "application/json"}


def body(text: str = "Kartenzahlung: CHF 23.50 bei Example Kiosk", **fields) -> dict:
    base = {
        "event_id": "evt-1",
        "app": "com.example.cards",
        "title": "",
        "text": text,
        "posted_at": clock.utcnow().isoformat(),
    }
    return {**base, **fields}


async def post(client, payload, headers=None):
    raw = payload if isinstance(payload, bytes | str) else json.dumps(payload)
    return await client.post(URL, content=raw, headers={**JSON, **(headers or {})})


async def card_for(db, client, last4="1111") -> Account:
    account = Account(user_id=client.user.id, name="Card", kind="card", currency="CHF", card_last4=last4)
    db.add(account)
    await db.flush()
    return account


async def rows(db, user_id):
    return list((await db.execute(select(Transaction).where(Transaction.user_id == user_id))).scalars())


async def test_requires_ingest_key(client, auth_client):
    assert (await post(client, body())).status_code == 401
    assert (await post(client, body(), {"X-API-Key": "fp_i_nope"})).status_code == 401
    # a signed-in browser session is not a key
    assert (await post(auth_client, body())).status_code == 401


async def test_write_key_rejected(agent_client):
    for scope in ("write", "read"):
        client = await agent_client(scope)
        assert (await post(client, body())).status_code == 403


async def test_ingest_key_is_rejected_everywhere_else(agent_client):
    client = await agent_client("ingest")
    for method, path in (
        ("GET", "/api/review"),
        ("GET", "/api/agent/accounts"),
        ("POST", "/api/import/statement"),
    ):
        response = await client.request(method, path)
        assert response.status_code in (401, 403, 404, 405, 415, 422), (path, response.status_code)
        assert response.status_code != 200


async def test_wrong_source_rejected(db, agent_client):
    # a key bound to a source that has no push format
    mail_key = await agent_client("ingest", ingest_source="valiant_mail")
    assert (await post(mail_key, body())).status_code == 403
    # a key for an unknown source
    unknown = await agent_client("ingest", ingest_source="somewhere_else")
    assert (await post(unknown, body())).status_code == 403
    # a body that names another source than the key's
    client = await agent_client("ingest")
    await card_for(db, client)
    assert (await post(client, body(source="valiant_mail"))).status_code == 403
    assert (await post(client, body(source="viseca_push"))).status_code == 201
    assert await db.scalar(select(func.count()).select_from(Notification)) == 1


async def test_pending_row_is_created_and_the_answer_carries_no_money(db, agent_client):
    client = await agent_client("ingest")
    account = await card_for(db, client)
    response = await post(client, body())
    assert response.status_code == 201
    answer = response.json()
    assert answer["status"] == "pending_created" and answer["retry"] is False
    assert "23.50" not in response.text and "Kiosk" not in response.text
    (row,) = await rows(db, client.user.id)
    assert (row.account_id, row.amount, row.status, row.source) == (
        account.id,
        Decimal("-23.50"),
        "pending",
        "viseca_push",
    )
    assert row.card_last4 is None
    audit = (await db.execute(select(AuditLog).where(AuditLog.action == "ingest.notification"))).scalar_one()
    assert audit.actor_kind == "ingest" and audit.entity_id == answer["notification_id"]


async def test_retry_is_a_noop_with_the_same_status(db, agent_client):
    client = await agent_client("ingest")
    await card_for(db, client)
    first = await post(client, body())
    again = await post(client, body())
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["retry"] is True
    assert again.json()["notification_id"] == first.json()["notification_id"]
    assert len(await rows(db, client.user.id)) == 1


async def test_without_an_id_the_content_hash_makes_a_retry_a_noop(db, agent_client):
    client = await agent_client("ingest")
    await card_for(db, client)
    payload = body()
    del payload["event_id"]
    assert (await post(client, payload)).status_code == 201
    assert (await post(client, payload)).status_code == 200
    assert len(await rows(db, client.user.id)) == 1


async def test_package_and_id_aliases(db, agent_client):
    client = await agent_client("ingest")
    await card_for(db, client)
    payload = body()
    payload["package"], payload["id"] = payload.pop("app"), payload.pop("event_id")
    assert (await post(client, payload)).status_code == 201
    assert (await post(client, payload)).status_code == 200


async def test_card_digits_route_between_two_cards(db, agent_client):
    client = await agent_client("ingest")
    await card_for(db, client, "1111")
    second = Account(user_id=client.user.id, name="Card 2", kind="card", currency="CHF", card_last4="2222")
    db.add(second)
    await db.flush()
    ok = await post(client, body("Kartenzahlung: CHF 5.00 bei Example Kiosk mit Karte 2222", event_id="e2"))
    assert ok.status_code == 201
    (row,) = await rows(db, client.user.id)
    assert row.account_id == second.id
    lost = await post(client, body("Kartenzahlung: CHF 6.00 bei Example Kiosk", event_id="e3"))
    assert lost.status_code == 202 and lost.json()["status"] == "unrouted"


async def test_declined_is_acknowledged_and_books_nothing(db, agent_client):
    client = await agent_client("ingest")
    await card_for(db, client)
    response = await post(client, body("Transaktion abgelehnt: CHF 23.50 bei Example Kiosk"))
    assert response.status_code == 200 and response.json()["status"] == "ignored"
    assert await rows(db, client.user.id) == []


async def test_old_posted_at_422(agent_client):
    client = await agent_client("ingest")
    old = (clock.utcnow() - dt.timedelta(days=8)).isoformat()
    assert (await post(client, body(posted_at=old))).status_code == 422
    recent = (clock.utcnow() - dt.timedelta(days=6)).isoformat()
    assert (await post(client, body(posted_at=recent))).status_code != 422


async def test_future_and_naive_posted_at_422(agent_client):
    client = await agent_client("ingest")
    future = (clock.utcnow() + dt.timedelta(minutes=11)).isoformat()
    assert (await post(client, body(posted_at=future))).status_code == 422
    naive = clock.utcnow().replace(tzinfo=None).isoformat()
    assert (await post(client, body(posted_at=naive))).status_code == 422


async def test_field_limits_422_without_echoing_the_text(agent_client):
    client = await agent_client("ingest")
    secret = "Geheimer Text " + "x" * 2000
    response = await post(client, body(secret))
    assert response.status_code == 422
    assert "Geheimer" not in response.text
    assert (await post(client, body(event_id="e" * 129))).status_code == 422
    assert (await post(client, {"title": "only a title"})).status_code == 422
    assert (await post(client, "not json")).status_code == 422


async def test_oversize_413(agent_client):
    client = await agent_client("ingest")
    big = json.dumps(body("x" * 9000))
    assert (await post(client, big)).status_code == 413

    async def chunks():
        yield b"{" + b" " * 5000
        yield b" " * 5000 + b"}"

    streamed = await client.post(URL, content=chunks(), headers=JSON)  # no Content-Length
    assert streamed.status_code == 413


async def test_json_only(agent_client):
    client = await agent_client("ingest")
    response = await client.post(URL, content=json.dumps(body()), headers={"Content-Type": "text/plain"})
    assert response.status_code == 415


async def test_unparsed_stored_encrypted_202(db, agent_client):
    client = await agent_client("ingest")
    await card_for(db, client)
    response = await post(client, body("Sonderbarer neuer Text 12", event_id="u1"))
    assert response.status_code == 202
    assert response.json()["status"] == "unparsed"
    (note,) = (await db.execute(select(Notification))).scalars().all()
    assert note.raw_text_enc is not None and note.raw_text_enc.startswith("enc:v1:")
    assert "Sonderbarer" not in note.raw_text_enc
    assert await rows(db, client.user.id) == []
    again = await post(client, body("Sonderbarer neuer Text 12", event_id="u1"))
    assert again.status_code == 200 and again.json()["status"] == "unparsed"


async def test_rate_limited(agent_client):
    client = await agent_client("ingest")
    limiter.enabled = True
    limiter.reset()
    codes = [
        (await post(client, body("Sonderbarer neuer Text", event_id=f"r{i}"))).status_code for i in range(61)
    ]
    assert codes[:60] == [202] * 60
    assert codes[60] == 429
    # another key has its own bucket
    other = await agent_client("ingest")
    assert (await post(other, body("Sonderbarer neuer Text", event_id="r0"))).status_code == 202


async def test_unknown_keys_are_rate_limited_per_address_before_the_lookup(client):
    """The route is reachable without a session, so made-up keys must not get unlimited lookups."""
    limiter.enabled = True
    limiter.reset()
    fake = {"X-API-Key": "fp_i_" + "A" * 43}
    codes = [(await post(client, body(), fake)).status_code for _ in range(121)]
    assert codes[:120] == [401] * 120
    assert codes[120] == 429


async def test_posting_never_logs_the_text(agent_client, caplog):
    client = await agent_client("ingest")
    with caplog.at_level("DEBUG"):
        await post(client, body("Streng vertraulicher Text 77", event_id="l1"))
    assert "vertraulich" not in caplog.text
