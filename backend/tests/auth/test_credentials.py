"""Change password and regenerate recovery codes from the session: re-authentication, lockout,
session invalidation and the audit trail."""

import httpx
import pyotp
from sqlalchemy import select

from app.core.passwords import verify_password
from app.core.tokens import recovery_code_digest
from app.models.audit import AuditLog
from app.models.user import RecoveryCode, UserSession
from tests.auth.conftest import ORIGIN, pair_state, post_login, session_cookie

NEW = "a-brand-new-passphrase-9"


def pw(owner, **extra):
    return {"current_password": owner.raw_password, "new_password": NEW, **extra}


async def enable_totp(auth_client, clock) -> str:
    owner = auth_client.user
    secret = (await auth_client.post("/api/auth/totp/setup", json={"password": owner.raw_password})).json()[
        "secret"
    ]
    assert (
        await auth_client.post(
            "/api/auth/totp/enable", json={"code": pyotp.TOTP(secret).at(int(clock.now.timestamp()))}
        )
    ).status_code == 200
    clock.advance(seconds=60)  # a fresh, unused step for the next code
    return secret


def code_now(secret: str, clock) -> str:
    return pyotp.TOTP(secret).at(int(clock.now.timestamp()))


async def actions(db, user_id) -> list[str]:
    return list((await db.execute(select(AuditLog.action).where(AuditLog.user_id == user_id))).scalars())


# ---- change password ----


async def test_change_password_success(clock, auth_client, db):
    owner = auth_client.user
    other = httpx.AsyncClient(transport=auth_client._transport, base_url="https://test")
    other_login = await post_login(other, owner.email, owner.raw_password)
    assert session_cookie(other_login)
    resp = await auth_client.post("/api/auth/password", json=pw(owner))
    assert resp.status_code == 204
    await db.refresh(owner)
    assert verify_password(owner.password_hash, NEW)
    # this session stays signed in, the other one ended
    assert (await auth_client.get("/api/auth/me")).status_code == 200
    assert (await other.get("/api/auth/me")).status_code == 401
    left = (await db.execute(select(UserSession).where(UserSession.user_id == owner.id))).scalars().all()
    assert len(left) == 1
    assert "auth.password_changed" in await actions(db, owner.id)
    # the new password logs in, the old one does not
    fresh = httpx.AsyncClient(transport=auth_client._transport, base_url="https://test")
    assert (await post_login(fresh, owner.email, NEW)).status_code == 200
    assert (await post_login(fresh, owner.email, owner.raw_password)).status_code == 401
    await other.aclose()
    await fresh.aclose()


async def test_wrong_current_password_changes_nothing_and_counts(clock, auth_client, db):
    owner = auth_client.user
    old_hash = owner.password_hash
    body = pw(owner, current_password="not-the-password-1")
    assert (await auth_client.post("/api/auth/password", json=body)).status_code == 401
    await db.refresh(owner)
    assert owner.password_hash == old_hash
    assert (await pair_state(db, owner.id))[0] == 1
    assert "auth.reauth_failed" in await actions(db, owner.id)


async def test_lockout_counts_and_blocks_the_right_password(clock, auth_client, db):
    owner = auth_client.user
    bad = pw(owner, current_password="not-the-password-1")
    for _ in range(5):
        assert (await auth_client.post("/api/auth/password", json=bad)).status_code == 401
    count, locked_until = await pair_state(db, owner.id)
    assert count == 5 and locked_until is not None
    assert (await auth_client.post("/api/auth/password", json=pw(owner))).status_code == 401
    await db.refresh(owner)
    assert verify_password(owner.password_hash, owner.raw_password)


async def test_new_password_policy(clock, auth_client, db):
    owner = auth_client.user
    for weak in ("short1", "aaaaaaaaaaaaaaaa", owner.email, owner.raw_password):
        resp = await auth_client.post("/api/auth/password", json=pw(owner, new_password=weak))
        assert resp.status_code == 422, weak
    await db.refresh(owner)
    assert verify_password(owner.password_hash, owner.raw_password)
    assert "auth.password_changed" not in await actions(db, owner.id)


async def test_totp_account_needs_a_code(clock, auth_client, db):
    owner = auth_client.user
    secret = await enable_totp(auth_client, clock)
    assert (await auth_client.post("/api/auth/password", json=pw(owner))).status_code == 401
    assert (await auth_client.post("/api/auth/password", json=pw(owner, code="000000"))).status_code == 401
    good = code_now(secret, clock)
    assert (await auth_client.post("/api/auth/password", json=pw(owner, code=good))).status_code == 204
    # a used code cannot be replayed
    again = {"current_password": NEW, "new_password": "yet-another-passphrase-7", "code": good}
    assert (await auth_client.post("/api/auth/password", json=again)).status_code == 401


async def test_change_password_needs_session_and_origin(clock, auth_client, client, user):
    owner = auth_client.user
    assert (await client.post("/api/auth/password", json=pw(owner), headers=ORIGIN)).status_code == 401
    auth_client.headers.pop("Origin")
    assert (await auth_client.post("/api/auth/password", json=pw(owner))).status_code == 403
    foreign = await auth_client.post(
        "/api/auth/password", json=pw(owner), headers={"Origin": "https://evil.example"}
    )
    assert foreign.status_code == 403


async def test_pending_session_cannot_change_password(clock, client, user, db):
    """A session that passed only the password step is not a signed-in session."""
    owner = await user()
    owner.totp_enabled_at = clock.now
    owner.totp_secret_enc = "x"
    await db.flush()
    login = await post_login(client, owner.email, owner.raw_password)
    assert login.json()["status"] == "totp_required"
    resp = await client.post("/api/auth/password", json=pw(owner), headers=ORIGIN)
    assert resp.status_code == 401


# ---- recovery codes ----


async def test_recovery_codes_regenerate(clock, auth_client, db):
    owner = auth_client.user
    secret = await enable_totp(auth_client, clock)
    old = (
        (await db.execute(select(RecoveryCode.code_hash).where(RecoveryCode.user_id == owner.id)))
        .scalars()
        .all()
    )
    assert len(old) == 10
    body = {"password": owner.raw_password, "code": code_now(secret, clock)}
    resp = await auth_client.post("/api/auth/recovery-codes", json=body)
    assert resp.status_code == 200
    codes = resp.json()["recovery_codes"]
    assert len(codes) == 10 and len(set(codes)) == 10
    stored = set(
        (await db.execute(select(RecoveryCode.code_hash).where(RecoveryCode.user_id == owner.id))).scalars()
    )
    assert stored == {recovery_code_digest(c) for c in codes}
    assert not stored & set(old)  # the old codes are gone at once
    assert "auth.recovery_codes_new" in await actions(db, owner.id)
    # an old code no longer signs in, a new one does
    clock.advance(seconds=1)
    fresh = httpx.AsyncClient(transport=auth_client._transport, base_url="https://test")
    await post_login(fresh, owner.email, owner.raw_password)
    bad = await fresh.post("/api/auth/totp", json={"recovery_code": "AAAA-AAAA-AAAA-AAAA"}, headers=ORIGIN)
    assert bad.status_code == 401
    good = await fresh.post("/api/auth/totp", json={"recovery_code": codes[0]}, headers=ORIGIN)
    assert good.status_code == 200
    await fresh.aclose()


async def test_recovery_codes_need_both_factors_and_count(clock, auth_client, db):
    owner = auth_client.user
    secret = await enable_totp(auth_client, clock)
    before = set(
        (await db.execute(select(RecoveryCode.code_hash).where(RecoveryCode.user_id == owner.id))).scalars()
    )
    wrong_pw = {"password": "not-the-password-1", "code": code_now(secret, clock)}
    assert (await auth_client.post("/api/auth/recovery-codes", json=wrong_pw)).status_code == 401
    wrong_code = {"password": owner.raw_password, "code": "000000"}
    assert (await auth_client.post("/api/auth/recovery-codes", json=wrong_code)).status_code == 401
    assert (
        await auth_client.post("/api/auth/recovery-codes", json={"password": owner.raw_password})
    ).status_code == 422
    after = set(
        (await db.execute(select(RecoveryCode.code_hash).where(RecoveryCode.user_id == owner.id))).scalars()
    )
    assert after == before
    assert (await pair_state(db, owner.id))[0] == 2  # both wrong answers counted toward the lock


async def test_recovery_codes_lockout(clock, auth_client, db):
    owner = auth_client.user
    secret = await enable_totp(auth_client, clock)
    for _ in range(5):
        await auth_client.post(
            "/api/auth/recovery-codes", json={"password": owner.raw_password, "code": "000000"}
        )
    good = {"password": owner.raw_password, "code": code_now(secret, clock)}
    assert (await auth_client.post("/api/auth/recovery-codes", json=good)).status_code == 401


async def test_recovery_codes_conflict_without_totp(clock, auth_client):
    owner = auth_client.user
    resp = await auth_client.post(
        "/api/auth/recovery-codes", json={"password": owner.raw_password, "code": "123456"}
    )
    assert resp.status_code == 409


async def test_recovery_codes_session_and_origin(clock, auth_client, client):
    body = {"password": "x", "code": "123456"}
    assert (await client.post("/api/auth/recovery-codes", json=body, headers=ORIGIN)).status_code == 401
    auth_client.headers.pop("Origin")
    assert (await auth_client.post("/api/auth/recovery-codes", json=body)).status_code == 403


async def test_change_password_rotates_the_kept_session_token(clock, auth_client, db):
    """A token that leaked before the change must be dead; the kept session continues on a new one."""
    from app.services.auth import sessions

    owner = auth_client.user
    old_token = next(c.value for c in auth_client.cookies.jar if c.name == sessions.cookie_name())
    assert old_token
    resp = await auth_client.post("/api/auth/password", json=pw(owner))
    assert resp.status_code == 204
    set_cookie = resp.headers.get("set-cookie", "")
    assert (
        sessions.cookie_name() in set_cookie and "HttpOnly" in set_cookie and "SameSite=strict" in set_cookie
    )
    new_token = resp.cookies.get(sessions.cookie_name())
    assert new_token and new_token != old_token

    def with_cookie(token):
        return httpx.AsyncClient(
            transport=auth_client._transport, base_url="https://test", cookies={sessions.cookie_name(): token}
        )

    kept, thief = with_cookie(new_token), with_cookie(old_token)
    assert (await kept.get("/api/auth/me")).status_code == 200  # the new cookie works
    assert (await thief.get("/api/auth/me")).status_code == 401  # the old token is dead
    await kept.aclose()
    await thief.aclose()
    rows = (await db.execute(select(UserSession).where(UserSession.user_id == owner.id))).scalars().all()
    assert len(rows) == 1
