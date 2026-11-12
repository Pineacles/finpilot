import datetime as dt
from typing import Annotated

import httpx
import pytest
from fastapi import Depends, FastAPI
from sqlalchemy import select

from app.api.deps.auth import require_ingest, require_key
from app.core.database import get_db
from app.core.tokens import scope_from_key_format, sha256_hex
from app.models.agent_key import AgentKey
from app.models.audit import AuditLog
from app.models.enums import AgentScope

READ_ROUTE = "/api/agent/budgets"
WRITE_BODY = {"pattern": "x", "category_id": "x"}


async def test_key_shown_once_stored_hashed(auth_client, db):
    resp = await auth_client.post(
        "/api/agent-keys",
        json={"name": "assistant", "scope": "write", "password": auth_client.user.raw_password},
    )
    assert resp.status_code == 201
    body = resp.json()
    key = body["key"]
    assert key.startswith("fp_w_") and len(key) == 48
    assert scope_from_key_format(key) == AgentScope.WRITE
    assert body["prefix"] == key[:12]
    row = (await db.execute(select(AgentKey).where(AgentKey.id == body["id"]))).scalar_one()
    assert row.key_hash == sha256_hex(key)
    assert key not in (row.key_hash, row.prefix, row.name)
    listing = await auth_client.get("/api/agent-keys")
    assert listing.status_code == 200
    assert key not in listing.text
    assert all("key" not in item for item in listing.json())
    audit = (await db.execute(select(AuditLog).where(AuditLog.action == "agent_key.create"))).scalar_one()
    assert audit.entity_id == row.id and audit.agent_key_id is None and audit.actor_kind == "user"
    assert key not in str(audit.after)


async def test_key_works_after_creation(auth_client, agent_client):
    created = (
        await auth_client.post(
            "/api/agent-keys", json={"name": "n", "scope": "read", "password": auth_client.user.raw_password}
        )
    ).json()
    other = httpx.AsyncClient(transport=auth_client._transport, base_url="https://test")
    resp = await other.get(READ_ROUTE, headers={"X-API-Key": created["key"]})
    assert resp.status_code == 200
    await other.aclose()


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "n", "scope": "ingest"},
        {"name": "n", "scope": "write", "ingest_source": "viseca_push"},
        {"name": "n", "scope": "admin"},
        {"name": "", "scope": "read"},
        {"name": "n", "scope": "read", "expires_days": 0},
        {"name": "n", "scope": "ingest", "ingest_source": "Bad Source!"},
    ],
)
async def test_invalid_key_requests_rejected(auth_client, payload):
    body = {"password": auth_client.user.raw_password, **payload}
    assert (await auth_client.post("/api/agent-keys", json=body)).status_code == 422


async def test_ingest_key_creation_and_expiry_days(clock, auth_client, db):
    resp = await auth_client.post(
        "/api/agent-keys",
        json={
            "name": "phone",
            "scope": "ingest",
            "ingest_source": "viseca_push",
            "expires_days": 30,
            "password": auth_client.user.raw_password,
        },
    )
    assert resp.status_code == 201
    assert resp.json()["key"].startswith("fp_i_")
    assert resp.json()["ingest_source"] == "viseca_push"
    assert dt.datetime.fromisoformat(resp.json()["expires_at"]) == clock.now + dt.timedelta(days=30)


async def test_read_key_can_read(agent_client):
    c = await agent_client("read")
    assert (await c.get(READ_ROUTE)).status_code == 200


async def test_read_key_cannot_write(agent_client):
    c = await agent_client("read")
    resp = await c.post("/api/agent/rules", json=WRITE_BODY)
    assert resp.status_code == 403
    assert (await c.delete("/api/agent/rules/x")).status_code == 403
    assert (await c.patch("/api/agent/transactions/x", json={})).status_code == 403


async def test_write_key_reads_and_writes(agent_client):
    c = await agent_client("write")
    assert (await c.get(READ_ROUTE)).status_code == 200
    # Authorised: the body is then rejected by validation, not by auth.
    assert (await c.post("/api/agent/rules", json={})).status_code == 422


async def test_ingest_key_only_ingest(agent_client):
    c = await agent_client("ingest")
    assert (await c.get(READ_ROUTE)).status_code == 403
    assert (await c.post("/api/agent/rules", json=WRITE_BODY)).status_code == 403
    assert (await c.get("/api/agent/summary")).status_code == 403
    for path in ("/api/settings", "/api/agent-keys", "/api/auth/me", "/api/dashboard/transactions"):
        assert (await c.get(path)).status_code == 401, path


def _ingest_app(db) -> FastAPI:
    app = FastAPI()

    async def override() -> object:
        yield db

    app.dependency_overrides[get_db] = override

    @app.post("/ingest")
    async def ingest(key: Annotated[AgentKey, Depends(require_ingest("viseca_push"))]) -> dict[str, str]:
        return {"key": key.id}

    @app.get("/read")
    async def read(key: Annotated[AgentKey, Depends(require_key(AgentScope.READ))]) -> dict[str, str]:
        return {"key": key.id}

    return app


async def test_ingest_dependency_accepts_only_matching_ingest_key(agent_client, db):
    app = _ingest_app(db)
    transport = httpx.ASGITransport(app=app)
    good = await agent_client("ingest", "viseca_push")
    wrong_source = await agent_client("ingest", "other_source")
    write = await agent_client("write")
    read = await agent_client("read")

    async def call(key: str, path: str = "/ingest", method: str = "POST") -> int:
        async with httpx.AsyncClient(transport=transport, base_url="https://test") as c:
            return (await c.request(method, path, headers={"X-API-Key": key})).status_code

    assert await call(good.raw_key) == 200
    assert await call(wrong_source.raw_key) == 403
    assert await call(write.raw_key) == 403
    assert await call(read.raw_key) == 403
    assert await call("fp_i_" + "x" * 43) == 401
    assert await call(good.raw_key, "/read", "GET") == 403  # ingest keys are rejected everywhere else


async def test_missing_and_malformed_key_401(client, agent_client):
    assert (await client.get(READ_ROUTE)).status_code == 401
    assert (await client.get(READ_ROUTE, headers={"X-API-Key": "garbage"})).status_code == 401
    c = await agent_client("write")
    # The stored hash is not a credential.
    assert (await client.get(READ_ROUTE, headers={"X-API-Key": sha256_hex(c.raw_key)})).status_code == 401


async def test_revoked_and_expired_rejected(agent_client, db, clock):
    c = await agent_client("write")
    row = (await db.execute(select(AgentKey).where(AgentKey.key_hash == sha256_hex(c.raw_key)))).scalar_one()
    assert (await c.get(READ_ROUTE)).status_code == 200

    row.expires_at = clock.now + dt.timedelta(minutes=5)
    await db.flush()
    assert (await c.get(READ_ROUTE)).status_code == 200
    clock.advance(minutes=5)
    assert (await c.get(READ_ROUTE)).status_code == 401

    row.expires_at = None
    await db.flush()
    assert (await c.get(READ_ROUTE)).status_code == 200
    row.revoked_at = clock.now
    await db.flush()
    assert (await c.get(READ_ROUTE)).status_code == 401


async def test_revoke_via_api(auth_client, db):
    created = (
        await auth_client.post(
            "/api/agent-keys", json={"name": "n", "scope": "write", "password": auth_client.user.raw_password}
        )
    ).json()
    other = httpx.AsyncClient(transport=auth_client._transport, base_url="https://test")
    headers = {"X-API-Key": created["key"]}
    assert (await other.get(READ_ROUTE, headers=headers)).status_code == 200
    assert (await auth_client.delete(f"/api/agent-keys/{created['id']}")).status_code == 204
    assert (await other.get(READ_ROUTE, headers=headers)).status_code == 401
    assert (await auth_client.delete("/api/agent-keys/not-a-uuid")).status_code == 404
    actions = (
        (await db.execute(select(AuditLog.action).where(AuditLog.entity_id == created["id"]))).scalars().all()
    )
    assert actions == ["agent_key.create", "agent_key.revoke"]
    await other.aclose()


async def test_key_cannot_manage_keys(agent_client):
    c = await agent_client("write")
    assert (await c.get("/api/agent-keys")).status_code == 401
    assert (
        await c.post("/api/agent-keys", json={"name": "n", "scope": "write", "password": "x" * 12})
    ).status_code == 401
    assert (await c.delete("/api/agent-keys/00000000-0000-4000-8000-000000000001")).status_code == 401
    assert (await c.get("/api/settings")).status_code == 401
    assert (await c.post("/api/auth/logout-all")).status_code == 401
    assert (await c.post("/api/auth/totp/setup", json={"password": "x" * 12})).status_code == 401


async def test_keys_are_per_user(auth_client, db, user):
    stranger = await user()
    row = (await db.execute(select(AgentKey).where(AgentKey.user_id == stranger.id))).scalar_one()
    assert (await auth_client.delete(f"/api/agent-keys/{row.id}")).status_code == 404
    await db.refresh(row)
    assert row.revoked_at is None
    assert all(k["id"] != row.id for k in (await auth_client.get("/api/agent-keys")).json())


async def test_last_used_updated_at_most_once_a_minute(agent_client, db, clock):
    c = await agent_client("read")
    row = (await db.execute(select(AgentKey).where(AgentKey.key_hash == sha256_hex(c.raw_key)))).scalar_one()
    await c.get(READ_ROUTE)
    first = row.last_used_at
    assert first == clock.now
    clock.advance(seconds=30)
    await c.get(READ_ROUTE)
    assert row.last_used_at == first
    clock.advance(seconds=31)
    await c.get(READ_ROUTE)
    assert row.last_used_at == clock.now
    assert row.last_used_ip


async def test_legacy_settings_routes_removed(auth_client):
    assert (await auth_client.post("/api/settings/api-key/regenerate")).status_code in (404, 405)
    body = (await auth_client.get("/api/settings")).json()
    assert "api_key" not in body
