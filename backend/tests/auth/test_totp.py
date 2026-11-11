import datetime as dt

import pyotp
from sqlalchemy import select

from app.core import totp
from app.core.tokens import recovery_code_digest
from app.models.audit import AuditLog
from app.models.user import RecoveryCode, User, UserSession
from app.services.auth import totp_setup
from tests.auth.conftest import ORIGIN, post_login, session_cookie


def code_at(secret: str, clock) -> str:
    return pyotp.TOTP(secret).at(int(clock.now.timestamp()))


async def totp_user(user, db, clock):
    secret = totp.new_secret()
    owner = await user()
    owner.totp_secret_enc = totp.encrypt_secret(secret)
    owner.totp_enabled_at = clock.now
    await db.flush()
    codes = await totp_setup.new_recovery_codes(db, owner)
    return owner, secret, codes


async def _pending(client, owner):
    resp = await post_login(client, owner.email, owner.raw_password)
    assert resp.json() == {"status": "totp_required"}
    return session_cookie(resp)


async def test_totp_required_flow(client, user, db, clock):
    owner, secret, _ = await totp_user(user, db, clock)
    pending = await _pending(client, owner)
    resp = await client.post("/api/auth/totp", json={"code": code_at(secret, clock)}, headers=ORIGIN)
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    active = session_cookie(resp)
    assert active and active != pending  # session fixation: the pending token is replaced
    states = (
        (await db.execute(select(UserSession.state).where(UserSession.user_id == owner.id))).scalars().all()
    )
    assert states == ["active"]
    me = await client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["totp_enabled"] is True


async def test_old_pending_token_is_dead_after_totp(client, user, db, clock):
    import httpx

    owner, secret, _ = await totp_user(user, db, clock)
    pending = await _pending(client, owner)
    await client.post("/api/auth/totp", json={"code": code_at(secret, clock)}, headers=ORIGIN)
    from app.services.auth import sessions

    replay = httpx.AsyncClient(
        transport=client._transport, base_url="https://test", cookies={sessions.cookie_name(): pending}
    )
    assert (await replay.get("/api/auth/me")).status_code == 401
    assert (
        await replay.post("/api/auth/totp", json={"code": code_at(secret, clock)}, headers=ORIGIN)
    ).status_code == 401
    await replay.aclose()


async def test_wrong_code_rejected(client, user, db, clock):
    owner, _secret, _ = await totp_user(user, db, clock)
    await _pending(client, owner)
    resp = await client.post("/api/auth/totp", json={"code": "000000"}, headers=ORIGIN)
    assert resp.status_code == 401
    assert resp.json() == {"detail": "Invalid code"}
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_code_replay_rejected(client, user, db, clock):
    owner, secret, _ = await totp_user(user, db, clock)
    code = code_at(secret, clock)
    await _pending(client, owner)
    assert (await client.post("/api/auth/totp", json={"code": code}, headers=ORIGIN)).status_code == 200
    await client.post("/api/auth/logout", headers=ORIGIN)
    await _pending(client, owner)
    replay = await client.post("/api/auth/totp", json={"code": code}, headers=ORIGIN)
    assert replay.status_code == 401
    clock.advance(seconds=30)
    fresh = await client.post("/api/auth/totp", json={"code": code_at(secret, clock)}, headers=ORIGIN)
    assert fresh.status_code == 200


async def test_older_step_than_last_used_rejected(client, user, db, clock):
    owner, secret, _ = await totp_user(user, db, clock)
    old = pyotp.TOTP(secret).at(int(clock.now.timestamp()) - 30)
    clock.advance(seconds=30)
    await _pending(client, owner)
    assert (
        await client.post("/api/auth/totp", json={"code": code_at(secret, clock)}, headers=ORIGIN)
    ).status_code == 200
    await client.post("/api/auth/logout", headers=ORIGIN)
    await _pending(client, owner)
    assert (await client.post("/api/auth/totp", json={"code": old}, headers=ORIGIN)).status_code == 401


async def test_code_outside_window_rejected(client, user, db, clock):
    owner, secret, _ = await totp_user(user, db, clock)
    stale = pyotp.TOTP(secret).at(int(clock.now.timestamp()) - 90)
    await _pending(client, owner)
    assert (await client.post("/api/auth/totp", json={"code": stale}, headers=ORIGIN)).status_code == 401


async def test_recovery_code_single_use(client, user, db, clock):
    owner, _secret, codes = await totp_user(user, db, clock)
    stored = (
        (await db.execute(select(RecoveryCode.code_hash).where(RecoveryCode.user_id == owner.id)))
        .scalars()
        .all()
    )
    assert len(stored) == 10
    assert all(c not in stored and len(h) == 64 for c, h in zip(codes, stored, strict=False))
    assert recovery_code_digest(codes[0]) in stored
    await _pending(client, owner)
    first = await client.post("/api/auth/totp", json={"recovery_code": codes[0].lower()}, headers=ORIGIN)
    assert first.status_code == 200
    await client.post("/api/auth/logout", headers=ORIGIN)
    await _pending(client, owner)
    again = await client.post("/api/auth/totp", json={"recovery_code": codes[0]}, headers=ORIGIN)
    assert again.status_code == 401
    other = await client.post("/api/auth/totp", json={"recovery_code": codes[1]}, headers=ORIGIN)
    assert other.status_code == 200
    actions = (await db.execute(select(AuditLog.action).where(AuditLog.user_id == owner.id))).scalars().all()
    assert actions.count("auth.recovery_code_used") == 2


async def test_totp_failures_count_toward_lockout(client, user, db, clock):
    owner, secret, _ = await totp_user(user, db, clock)
    await _pending(client, owner)
    for _ in range(5):
        assert (
            await client.post("/api/auth/totp", json={"code": "000000"}, headers=ORIGIN)
        ).status_code == 401
    await db.refresh(owner)
    assert owner.failed_login_count == 5
    assert owner.locked_until == clock.now + dt.timedelta(minutes=15)
    # Even the right code is refused while locked.
    right = await client.post("/api/auth/totp", json={"code": code_at(secret, clock)}, headers=ORIGIN)
    assert right.status_code == 401
    # And a fresh password login is refused too.
    assert (await post_login(client, owner.email, owner.raw_password)).status_code == 401


async def test_request_needs_exactly_one_of_code_or_recovery(client, user, db, clock):
    owner, _secret, _ = await totp_user(user, db, clock)
    await _pending(client, owner)
    assert (await client.post("/api/auth/totp", json={}, headers=ORIGIN)).status_code == 422
    both = {"code": "123456", "recovery_code": "AAAA-AAAA-AAAA-AAAA"}
    assert (await client.post("/api/auth/totp", json=both, headers=ORIGIN)).status_code == 422


async def test_totp_endpoint_without_pending_session_401(client):
    assert (await client.post("/api/auth/totp", json={"code": "123456"}, headers=ORIGIN)).status_code == 401


async def test_secret_is_encrypted_at_rest(clock, auth_client, db):
    resp = await auth_client.post("/api/auth/totp/setup", json={"password": auth_client.user.raw_password})
    assert resp.status_code == 200
    secret = resp.json()["secret"]
    assert resp.json()["otpauth_uri"].startswith("otpauth://totp/")
    await db.refresh(auth_client.user)
    stored = auth_client.user.totp_secret_enc
    assert stored and secret not in stored
    assert auth_client.user.totp_enabled_at is None  # not enforced until a code confirms it


async def test_setup_needs_password(auth_client, db):
    resp = await auth_client.post("/api/auth/totp/setup", json={"password": "wrong-password-123"})
    assert resp.status_code == 401
    await db.refresh(auth_client.user)
    assert auth_client.user.totp_secret_enc is None
    assert auth_client.user.failed_login_count == 1


async def test_enable_then_disable_via_api(clock, auth_client, db):
    owner = auth_client.user
    secret = (await auth_client.post("/api/auth/totp/setup", json={"password": owner.raw_password})).json()[
        "secret"
    ]
    bad = await auth_client.post("/api/auth/totp/enable", json={"code": "000000"})
    assert bad.status_code == 401
    enabled = await auth_client.post("/api/auth/totp/enable", json={"code": code_at(secret, clock)})
    assert enabled.status_code == 200
    codes = enabled.json()["recovery_codes"]
    assert len(codes) == 10 and len(codes[0]) == 19 and codes[0].count("-") == 3
    await db.refresh(owner)
    assert owner.totp_enabled_at is not None
    assert owner.token_version == 1
    # The calling session survives the bump, everything else would not.
    assert (await auth_client.get("/api/auth/me")).json()["totp_enabled"] is True
    # Disabling needs the password and a fresh code (the enable code is spent).
    no_code = await auth_client.post(
        "/api/auth/totp/disable", json={"password": owner.raw_password, "code": code_at(secret, clock)}
    )
    assert no_code.status_code == 401
    clock.advance(seconds=30)
    ok = await auth_client.post(
        "/api/auth/totp/disable", json={"password": owner.raw_password, "code": code_at(secret, clock)}
    )
    assert ok.status_code == 204
    await db.refresh(owner)
    assert owner.totp_secret_enc is None and owner.totp_enabled_at is None
    remaining = (
        (await db.execute(select(RecoveryCode).where(RecoveryCode.user_id == owner.id))).scalars().all()
    )
    assert remaining == []
    actions = (await db.execute(select(AuditLog.action).where(AuditLog.user_id == owner.id))).scalars().all()
    assert "auth.totp_enabled" in actions and "auth.totp_disabled" in actions


async def test_enable_ends_other_sessions(clock, auth_client, db):
    import httpx

    owner = auth_client.user
    other = httpx.AsyncClient(transport=auth_client._transport, base_url="https://test")
    await post_login(other, owner.email, owner.raw_password)
    assert (await other.get("/api/auth/me")).status_code == 200
    secret = (await auth_client.post("/api/auth/totp/setup", json={"password": owner.raw_password})).json()[
        "secret"
    ]
    await auth_client.post("/api/auth/totp/enable", json={"code": code_at(secret, clock)})
    assert (await other.get("/api/auth/me")).status_code == 401
    await other.aclose()


async def test_setup_refused_without_encryption_key(auth_client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", "")
    resp = await auth_client.post("/api/auth/totp/setup", json={"password": auth_client.user.raw_password})
    assert resp.status_code == 503


async def test_enabled_user_cannot_start_setup_again(clock, auth_client, db):
    owner = auth_client.user
    owner.totp_secret_enc = totp.encrypt_secret(totp.new_secret())
    owner.totp_enabled_at = dt.datetime.now(dt.UTC)
    await db.flush()
    resp = await auth_client.post("/api/auth/totp/setup", json={"password": owner.raw_password})
    assert resp.status_code == 409
    assert (await db.get(User, owner.id)).totp_enabled_at is not None
