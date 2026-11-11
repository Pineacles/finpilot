import datetime as dt

import httpx
from sqlalchemy import func, select

from app.core.tokens import sha256_hex
from app.models.user import User, UserSession
from app.services.auth import sessions
from tests.auth.conftest import ORIGIN, post_login, session_cookie


async def _login(client, owner) -> str:
    resp = await post_login(client, owner.email, owner.raw_password)
    assert resp.status_code == 200
    token = session_cookie(resp)
    assert token
    return token


async def _count(db, user_id: str) -> int:
    return (
        await db.execute(select(func.count()).select_from(UserSession).where(UserSession.user_id == user_id))
    ).scalar_one()


async def test_token_stored_hashed(client, user, db):
    owner = await user()
    token = await _login(client, owner)
    row = (await db.execute(select(UserSession).where(UserSession.user_id == owner.id))).scalar_one()
    assert row.token_hash == sha256_hex(token)
    assert token not in row.token_hash
    assert len(token) == 43
    assert row.state == "active"
    assert row.token_version == owner.token_version


async def test_me_with_cookie_and_without(client, user):
    owner = await user()
    assert (await client.get("/api/auth/me")).status_code == 401
    await _login(client, owner)
    me = await client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == owner.email
    assert me.json()["totp_enabled"] is False


async def test_logout_deletes_row(client, user, db):
    owner = await user()
    token = await _login(client, owner)
    resp = await client.post("/api/auth/logout", headers=ORIGIN)
    assert resp.status_code == 204
    assert await _count(db, owner.id) == 0
    assert "max-age=0" in resp.headers["set-cookie"].lower()
    # Replaying the old token fails: revocation is server side, not just a cleared cookie.
    replay = httpx.AsyncClient(
        transport=client._transport, base_url="https://test", cookies={sessions.cookie_name(): token}
    )
    assert (await replay.get("/api/auth/me")).status_code == 401
    await replay.aclose()


async def test_login_issues_new_token_and_drops_old_session(client, user, db):
    """Session fixation: a login never keeps the id the request arrived with."""
    owner = await user()
    first = await _login(client, owner)
    second = await _login(client, owner)  # the client still sends the first cookie
    assert second != first
    hashes = (
        (await db.execute(select(UserSession.token_hash).where(UserSession.user_id == owner.id)))
        .scalars()
        .all()
    )
    assert hashes == [sha256_hex(second)]


async def test_planted_cookie_is_not_adopted(client, user, db):
    owner = await user()
    client.cookies.set(sessions.cookie_name(), "attacker-chosen-value")
    token = await _login(client, owner)
    assert token != "attacker-chosen-value"


async def test_token_version_bump_kills_sessions(client, user, db):
    owner = await user()
    await _login(client, owner)
    assert (await client.get("/api/auth/me")).status_code == 200
    owner.token_version += 1
    await db.flush()
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_logout_all_ends_every_session(client, user, db):
    owner = await user()
    await _login(client, owner)
    other = httpx.AsyncClient(transport=client._transport, base_url="https://test")
    other_token = session_cookie(await post_login(other, owner.email, owner.raw_password))
    assert other_token
    assert (await client.post("/api/auth/logout-all", headers=ORIGIN)).status_code == 204
    assert (await client.get("/api/auth/me")).status_code == 401
    assert (await other.get("/api/auth/me")).status_code == 401
    await db.refresh(owner)
    assert owner.token_version == 1
    assert await _count(db, owner.id) == 0
    await other.aclose()


async def test_idle_expiry(client, user, clock):
    owner = await user()
    await _login(client, owner)
    clock.advance(days=6, hours=23)
    assert (await client.get("/api/auth/me")).status_code == 200  # slides the idle window
    clock.advance(days=6, hours=23)
    assert (await client.get("/api/auth/me")).status_code == 200
    clock.advance(days=7, minutes=1)
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_absolute_expiry(client, user, clock):
    owner = await user()
    await _login(client, owner)
    for _ in range(4):  # day 24, an active user is never idle
        clock.advance(days=6)
        assert (await client.get("/api/auth/me")).status_code == 200
    clock.advance(days=6)  # day 30 exactly
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_last_seen_written_at_most_every_five_minutes(client, user, db, clock):
    owner = await user()
    await _login(client, owner)
    row = (await db.execute(select(UserSession).where(UserSession.user_id == owner.id))).scalar_one()
    start = row.last_seen_at
    clock.advance(minutes=4)
    await client.get("/api/auth/me")
    await db.refresh(row)
    assert row.last_seen_at == start
    clock.advance(minutes=2)
    await client.get("/api/auth/me")
    await db.refresh(row)
    assert row.last_seen_at == clock.now


async def test_revoked_session_rejected(client, user, db):
    owner = await user()
    await _login(client, owner)
    listing = (await client.get("/api/auth/sessions")).json()
    assert len(listing) == 1 and listing[0]["current"] is True
    resp = await client.delete(f"/api/auth/sessions/{listing[0]['id']}", headers=ORIGIN)
    assert resp.status_code == 204
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_cannot_revoke_foreign_session(client, user, db):
    owner = await user()
    stranger = await user()
    other = httpx.AsyncClient(transport=client._transport, base_url="https://test")
    await post_login(other, stranger.email, stranger.raw_password)
    foreign = (await other.get("/api/auth/sessions")).json()[0]["id"]
    await _login(client, owner)
    assert (await client.delete(f"/api/auth/sessions/{foreign}", headers=ORIGIN)).status_code == 404
    assert (await other.get("/api/auth/me")).status_code == 200
    assert (await client.delete("/api/auth/sessions/not-a-uuid", headers=ORIGIN)).status_code == 404
    await other.aclose()


async def test_mfa_pending_session_cannot_call_api(client, user, db):
    from app.core import totp

    owner = await user()
    owner.totp_secret_enc = totp.encrypt_secret(totp.new_secret())
    owner.totp_enabled_at = dt.datetime.now(dt.UTC)
    await db.flush()
    resp = await post_login(client, owner.email, owner.raw_password)
    assert resp.json() == {"status": "totp_required"}
    assert session_cookie(resp)
    for path in ("/api/auth/me", "/api/auth/sessions", "/api/settings", "/api/agent-keys"):
        assert (await client.get(path)).status_code == 401, path
    assert (await client.post("/api/auth/logout", headers=ORIGIN)).status_code == 401


async def test_mfa_pending_session_expires_after_five_minutes(client, user, db, clock):
    from app.core import totp

    secret = totp.new_secret()
    owner = await user()
    owner.totp_secret_enc = totp.encrypt_secret(secret)
    owner.totp_enabled_at = dt.datetime.now(dt.UTC)
    await db.flush()
    await post_login(client, owner.email, owner.raw_password)
    clock.advance(minutes=5, seconds=1)
    resp = await client.post("/api/auth/totp", json={"code": "123456"}, headers=ORIGIN)
    assert resp.status_code == 401


async def test_user_delete_cascades_sessions(client, user, db):
    owner = await user()
    await _login(client, owner)
    await db.delete(await db.get(User, owner.id))
    await db.flush()
    assert await _count(db, owner.id) == 0
