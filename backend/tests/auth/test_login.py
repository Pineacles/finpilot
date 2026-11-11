import datetime as dt

import pyotp
import pytest
from sqlalchemy import select

from app.core import passwords
from app.models.audit import AuditLog
from app.models.user import User, UserSession
from app.services.auth import login as login_svc
from tests.auth.conftest import ORIGIN, post_login, session_cookie

GENERIC = {"detail": "Invalid credentials"}


async def test_login_sets_httponly_strict_cookie(client, user):
    owner = await user()
    resp = await post_login(client, owner.email, owner.raw_password)
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    cookie = resp.headers["set-cookie"]
    assert cookie.startswith("__Host-fp_session=")
    lowered = cookie.lower()
    assert "httponly" in lowered
    assert "secure" in lowered
    assert "samesite=strict" in lowered
    assert "path=/" in lowered
    assert "domain" not in lowered
    # The token itself is not in the body.
    assert session_cookie(resp) not in resp.text


async def test_dev_cookie_switch_drops_prefix_and_secure(client, user, dev_cookie_settings):
    owner = await user()
    resp = await client.post(
        "/api/auth/login", json={"email": owner.email, "password": owner.raw_password}, headers=ORIGIN
    )
    cookie = resp.headers["set-cookie"]
    assert cookie.startswith("fp_session=")
    assert "secure" not in cookie.lower()
    assert "httponly" in cookie.lower()


def test_insecure_cookies_refused_outside_development():
    from app.core.config import Settings

    with pytest.raises(ValueError, match="COOKIE_SECURE"):
        Settings(COOKIE_SECURE=False, ENVIRONMENT="production")
    Settings(COOKIE_SECURE=False, ENVIRONMENT="development")


async def test_wrong_password_401_generic(client, user):
    owner = await user()
    resp = await post_login(client, owner.email, "definitely-wrong-password")
    assert resp.status_code == 401
    assert resp.json() == GENERIC
    assert "set-cookie" not in resp.headers


async def test_unknown_email_and_wrong_password_are_indistinguishable(client, user):
    owner = await user()
    wrong = await post_login(client, owner.email, "definitely-wrong-password")
    unknown = await post_login(client, "nobody@example.test", "definitely-wrong-password")
    assert (wrong.status_code, wrong.json()) == (unknown.status_code, unknown.json())
    assert wrong.headers.keys() == unknown.headers.keys()
    assert wrong.headers["content-length"] == unknown.headers["content-length"]


async def test_unknown_email_takes_comparable_time(client, user, monkeypatch):
    """Both paths run exactly one argon2 verification (the unknown one against the dummy hash)."""
    owner = await user()
    calls: list[str] = []
    real = passwords.verify_password_async

    async def spy(password_hash: str, password: str) -> bool:
        calls.append(password_hash)
        return await real(password_hash, password)

    monkeypatch.setattr(login_svc, "verify_password_async", spy)
    await post_login(client, owner.email, "definitely-wrong-password")
    assert calls == [owner.password_hash]
    calls.clear()
    await post_login(client, "nobody@example.test", "definitely-wrong-password")
    assert calls == [passwords.DUMMY_HASH]
    assert passwords.DUMMY_HASH.startswith("$argon2id$")


async def test_locked_account_still_runs_one_verification(client, user, db, monkeypatch):
    owner = await user()
    owner.locked_until = dt.datetime.now(dt.UTC) + dt.timedelta(hours=1)
    await db.flush()
    calls: list[str] = []
    real = passwords.verify_password_async

    async def spy(h: str, p: str) -> bool:
        calls.append(h)
        return await real(h, p)

    monkeypatch.setattr(login_svc, "verify_password_async", spy)
    resp = await post_login(client, owner.email, owner.raw_password)
    assert resp.status_code == 401
    assert len(calls) == 1


async def test_lockout_after_five_failures(client, user, db, clock):
    owner = await user()
    for _ in range(4):
        await post_login(client, owner.email, "definitely-wrong-password")
    refreshed = await db.get(User, owner.id)
    assert refreshed.failed_login_count == 4
    assert refreshed.locked_until is None
    await post_login(client, owner.email, "definitely-wrong-password")
    await db.refresh(owner)
    assert owner.failed_login_count == 5
    assert owner.locked_until == clock.now + dt.timedelta(minutes=15)
    actions = (await db.execute(select(AuditLog.action).where(AuditLog.user_id == owner.id))).scalars().all()
    assert actions.count("auth.login_failed") == 5
    assert "auth.lockout" in actions


def test_lock_is_capped_at_fifteen_minutes():
    assert login_svc.lock_duration(4) is None
    assert login_svc.lock_duration(5) == dt.timedelta(minutes=15)
    # Owner decision: the lock never grows beyond 15 minutes.
    assert login_svc.lock_duration(6) == dt.timedelta(minutes=15)
    assert login_svc.lock_duration(12) == dt.timedelta(minutes=15)
    assert login_svc.lock_duration(10_000) == dt.timedelta(minutes=15)


async def test_locked_correct_password_still_401(client, user, db, clock):
    owner = await user()
    for _ in range(5):
        await post_login(client, owner.email, "definitely-wrong-password")
    resp = await post_login(client, owner.email, owner.raw_password)
    assert resp.status_code == 401
    assert resp.json() == GENERIC
    assert "set-cookie" not in resp.headers
    actions = (await db.execute(select(AuditLog.action).where(AuditLog.user_id == owner.id))).scalars().all()
    assert "auth.login_locked" in actions


async def test_lock_expires_and_unlocks(client, user, db, clock):
    owner = await user()
    for _ in range(5):
        await post_login(client, owner.email, "definitely-wrong-password")
    clock.advance(minutes=14)
    assert (await post_login(client, owner.email, owner.raw_password)).status_code == 401
    clock.advance(minutes=2)
    ok = await post_login(client, owner.email, owner.raw_password)
    assert ok.status_code == 200
    await db.refresh(owner)
    assert owner.failed_login_count == 0
    assert owner.locked_until is None


async def test_repeated_lock_stays_fifteen_minutes(client, user, db, clock):
    owner = await user()
    for _ in range(5):
        await post_login(client, owner.email, "definitely-wrong-password")
    clock.advance(minutes=16)
    await post_login(client, owner.email, "definitely-wrong-password")
    await db.refresh(owner)
    assert owner.failed_login_count == 6
    assert owner.locked_until == clock.now + dt.timedelta(minutes=15)


async def test_success_resets_counter(client, user, db):
    owner = await user()
    for _ in range(3):
        await post_login(client, owner.email, "definitely-wrong-password")
    assert (await post_login(client, owner.email, owner.raw_password)).status_code == 200
    await db.refresh(owner)
    assert owner.failed_login_count == 0
    assert owner.last_login_at is not None
    actions = (await db.execute(select(AuditLog.action).where(AuditLog.user_id == owner.id))).scalars().all()
    assert "auth.login" in actions


async def test_rehash_on_login(client, user, db):
    from argon2 import PasswordHasher

    owner = await user()
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(owner.raw_password)
    owner.password_hash = weak
    await db.flush()
    assert passwords.needs_rehash(weak)
    assert (await post_login(client, owner.email, owner.raw_password)).status_code == 200
    await db.refresh(owner)
    assert owner.password_hash != weak
    assert not passwords.needs_rehash(owner.password_hash)
    assert passwords.verify_password(owner.password_hash, owner.raw_password)


async def test_email_is_case_insensitive(client, user):
    owner = await user(email="mixed@example.test")
    assert (await post_login(client, "  MIXED@Example.Test ", owner.raw_password)).status_code == 200


async def test_login_without_origin_403(client, user):
    owner = await user()
    resp = await client.post("/api/auth/login", json={"email": owner.email, "password": owner.raw_password})
    assert resp.status_code == 403


async def test_login_rate_limited_per_ip(client, user):
    from app.core.ratelimit import limiter

    limiter.enabled = True
    limiter.reset()
    owner = await user()
    codes = [
        (await post_login(client, owner.email, "definitely-wrong-password")).status_code for _ in range(11)
    ]
    assert codes[:10] == [401] * 10
    assert codes[10] == 429


def test_password_length_rules():
    with pytest.raises(ValueError, match="characters"):
        passwords.hash_password("short")
    with pytest.raises(ValueError, match="characters"):
        passwords.hash_password("x" * 1025)
    h = passwords.hash_password("x" * 1024)
    assert passwords.verify_password(h, "x" * 1024)
    assert not passwords.verify_password(h, "x" * 1025)
    assert not passwords.verify_password("not-a-hash", "whatever-password")


async def test_totp_user_gets_pending_state_not_ok(client, user, db):
    from app.core import totp

    secret = totp.new_secret()
    owner = await user()
    owner.totp_secret_enc = totp.encrypt_secret(secret)
    owner.totp_enabled_at = dt.datetime.now(dt.UTC)
    await db.flush()
    resp = await post_login(client, owner.email, owner.raw_password)
    assert resp.json() == {"status": "totp_required"}
    row = (await db.execute(select(UserSession).where(UserSession.user_id == owner.id))).scalar_one()
    assert row.state == "mfa_pending"
    assert pyotp.TOTP(secret).now()
