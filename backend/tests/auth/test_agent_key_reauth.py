"""Creating an agent key re-checks the password and TOTP; keys expire by default; bulk revoke."""

import datetime as dt

import pyotp
from sqlalchemy import select

from app.models.agent_key import AgentKey
from app.models.audit import AuditLog
from app.services.auth import admin
from tests.auth.conftest import pair_state


def body(owner, **extra):
    return {"name": "assistant", "scope": "read", "password": owner.raw_password, **extra}


async def test_missing_or_wrong_password_creates_nothing(clock, auth_client, db):
    owner = auth_client.user
    no_password = await auth_client.post("/api/agent-keys", json={"name": "n", "scope": "read"})
    assert no_password.status_code == 422
    wrong = await auth_client.post("/api/agent-keys", json=body(owner, password="wrong-password-123"))
    assert wrong.status_code == 401
    keys = (await db.execute(select(AgentKey).where(AgentKey.user_id == owner.id))).scalars().all()
    assert len(keys) == 1  # only the fixture's own key
    assert (await pair_state(db, owner.id))[0] == 1  # the failure counted toward the lock


async def test_repeated_wrong_passwords_lock_creation(clock, auth_client, db):
    owner = auth_client.user
    for _ in range(5):
        await auth_client.post("/api/agent-keys", json=body(owner, password="wrong-password-123"))
    resp = await auth_client.post("/api/agent-keys", json=body(owner))
    assert resp.status_code == 401  # locked: even the right password is refused


async def test_default_expiry_is_90_days(clock, auth_client):
    resp = await auth_client.post("/api/agent-keys", json=body(auth_client.user))
    assert resp.status_code == 201
    assert dt.datetime.fromisoformat(resp.json()["expires_at"]) == clock.now + dt.timedelta(days=90)


async def test_totp_account_needs_a_valid_code(clock, auth_client, db):
    owner = auth_client.user
    secret = (await auth_client.post("/api/auth/totp/setup", json={"password": owner.raw_password})).json()[
        "secret"
    ]
    step = int(clock.now.timestamp())
    assert (
        await auth_client.post("/api/auth/totp/enable", json={"code": pyotp.TOTP(secret).at(step)})
    ).status_code == 200
    # Password alone is not enough.
    assert (await auth_client.post("/api/agent-keys", json=body(owner))).status_code == 401
    assert (await auth_client.post("/api/agent-keys", json=body(owner, code="000000"))).status_code == 401
    clock.advance(seconds=60)  # a fresh, unused step
    good = pyotp.TOTP(secret).at(int(clock.now.timestamp()))
    ok = await auth_client.post("/api/agent-keys", json=body(owner, code=good))
    assert ok.status_code == 201
    # The same code cannot be replayed.
    assert (await auth_client.post("/api/agent-keys", json=body(owner, code=good))).status_code == 401


async def test_logout_all_can_revoke_agent_keys(clock, auth_client, db):
    owner = auth_client.user
    await auth_client.post("/api/agent-keys", json=body(owner))
    resp = await auth_client.post("/api/auth/logout-all", json={"revoke_agent_keys": True})
    assert resp.status_code == 204
    keys = (await db.execute(select(AgentKey).where(AgentKey.user_id == owner.id))).scalars().all()
    assert len(keys) == 2 and all(k.revoked_at is not None for k in keys)
    actions = (await db.execute(select(AuditLog.action).where(AuditLog.user_id == owner.id))).scalars().all()
    assert "agent_key.revoke_all" in actions


async def test_logout_all_without_the_option_keeps_keys(clock, auth_client, db):
    owner = auth_client.user
    assert (await auth_client.post("/api/auth/logout-all")).status_code == 204
    keys = (await db.execute(select(AgentKey).where(AgentKey.user_id == owner.id))).scalars().all()
    assert keys and all(k.revoked_at is None for k in keys)


async def test_cli_reset_password_can_revoke_agent_keys(clock, db, user):
    owner = await user()
    await admin.reset_password(db, owner, "a-new-long-password-1", revoke_agent_keys=True, now=clock.now)
    keys = (await db.execute(select(AgentKey).where(AgentKey.user_id == owner.id))).scalars().all()
    assert keys and all(k.revoked_at is not None for k in keys)
