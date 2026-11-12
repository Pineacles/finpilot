"""Lockout per (account, client IP): a stranger who knows the e-mail cannot keep the owner out."""

import datetime as dt

import httpx
from sqlalchemy import func, select

from app.core.config import settings
from app.main import app
from app.models.user import LoginFailure
from app.services.auth import admin
from app.services.auth import login as login_svc
from tests.auth.conftest import ORIGIN, pair_state, post_login

WRONG = "definitely-wrong-password"
ATTACKER = "203.0.113.50"
OWNER = "198.51.100.7"
GENERIC = {"detail": "Invalid credentials"}


def at(ip: str) -> httpx.AsyncClient:
    """A client whose TCP peer is `ip` (the override of get_db comes from the `client` fixture)."""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(ip, 4321)), base_url="https://test"
    )


async def test_attacker_ip_locked_while_owner_ip_logs_in(client, user, db):
    owner = await user()
    async with at(ATTACKER) as attacker, at(OWNER) as home:
        for _ in range(5):
            assert (await post_login(attacker, owner.email, WRONG)).status_code == 401
        # The attacker is locked, even with the right password.
        locked = await post_login(attacker, owner.email, owner.raw_password)
        assert locked.status_code == 401
        # The owner, from another address, is not.
        assert (await post_login(home, owner.email, owner.raw_password)).status_code == 200
    assert (await pair_state(db, owner.id, ATTACKER))[1] is not None
    assert await pair_state(db, owner.id, OWNER) == (0, None)
    await db.refresh(owner)
    assert owner.locked_until is None


async def test_responses_are_indistinguishable(client, user):
    owner = await user()
    async with at(ATTACKER) as attacker:
        wrong = await post_login(attacker, owner.email, WRONG)
        for _ in range(5):
            await post_login(attacker, owner.email, WRONG)
        pair_locked = await post_login(attacker, owner.email, owner.raw_password)
    owner.locked_until = dt.datetime.now(dt.UTC) + dt.timedelta(hours=1)
    async with at(OWNER) as home:
        account_locked = await post_login(home, owner.email, owner.raw_password)
    for resp in (wrong, pair_locked, account_locked):
        assert resp.status_code == 401
        assert resp.json() == GENERIC
        assert "set-cookie" not in resp.headers


async def test_account_ceiling_engages_across_many_ips(client, user, db, monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_ACCOUNT_CEILING", 12)
    owner = await user()
    for i in range(11):
        async with at(f"203.0.113.{i + 1}") as c:
            await post_login(c, owner.email, WRONG)
    await db.refresh(owner)
    assert owner.locked_until is None  # 11 failures from 11 IPs: no pair or account lock yet
    async with at("203.0.113.99") as c:
        await post_login(c, owner.email, WRONG)
    await db.refresh(owner)
    assert owner.locked_until is not None
    async with at(OWNER) as home:
        resp = await post_login(home, owner.email, owner.raw_password)
    assert resp.status_code == 401


async def test_account_counter_decays_after_an_hour(client, user, db, clock, monkeypatch):
    monkeypatch.setattr(settings, "LOGIN_ACCOUNT_CEILING", 3)
    owner = await user()
    for i in range(2):
        async with at(f"203.0.113.{i + 1}") as c:
            await post_login(c, owner.email, WRONG)
    clock.advance(minutes=61)
    async with at("203.0.113.9") as c:
        await post_login(c, owner.email, WRONG)
    await db.refresh(owner)
    assert owner.failed_login_count == 1
    assert owner.locked_until is None


async def test_only_a_keyed_hash_of_the_ip_is_stored(client, user, db):
    owner = await user()
    async with at(ATTACKER) as attacker:
        await post_login(attacker, owner.email, WRONG)
    rows = (await db.execute(select(LoginFailure.ip_hash))).scalars().all()
    assert rows and all(ATTACKER not in r and len(r) == 64 for r in rows)
    assert rows == [login_svc.ip_digest(ATTACKER)]


async def test_success_only_clears_the_own_client(client, user, db):
    owner = await user()
    async with at(ATTACKER) as attacker, at(OWNER) as home:
        for _ in range(3):
            await post_login(attacker, owner.email, WRONG)
        await post_login(home, owner.email, WRONG)
        assert (await post_login(home, owner.email, owner.raw_password)).status_code == 200
    assert (await pair_state(db, owner.id, ATTACKER))[0] == 3
    assert await pair_state(db, owner.id, OWNER) == (0, None)


async def test_prune_drops_stale_rows_and_bounds_a_users_rows(client, user, db, clock, monkeypatch):
    monkeypatch.setattr(login_svc, "MAX_PAIR_ROWS_PER_USER", 5)
    owner = await user()
    for i in range(8):
        async with at(f"203.0.113.{i + 1}") as c:
            await post_login(c, owner.email, WRONG)
            clock.advance(seconds=1)
    total = (await db.execute(select(func.count()).select_from(LoginFailure))).scalar_one()
    assert total == 5  # bounded on write
    clock.advance(hours=25)
    await login_svc.prune_failures(db, clock.now)  # what the session cleanup job runs
    total = (await db.execute(select(func.count()).select_from(LoginFailure))).scalar_one()
    assert total == 0


async def test_unlock_clears_pairs_and_account(client, user, db):
    owner = await user()
    async with at(ATTACKER) as attacker:
        for _ in range(5):
            await post_login(attacker, owner.email, WRONG)
    owner.locked_until = dt.datetime.now(dt.UTC) + dt.timedelta(hours=1)
    assert await admin.unlock_user(db, owner) is True
    assert await pair_state(db, owner.id, ATTACKER) == (0, None)
    await db.refresh(owner)
    assert owner.locked_until is None and owner.failed_login_count == 0
    async with at(ATTACKER) as attacker:
        assert (await post_login(attacker, owner.email, owner.raw_password)).status_code == 200


async def test_forged_forwarded_header_does_not_dodge_the_pair_lock(client, user, db):
    owner = await user()  # TRUST_PROXY_HEADERS is off: X-Forwarded-For must be ignored
    async with at(ATTACKER) as attacker:
        for i in range(5):
            await attacker.post(
                "/api/auth/login",
                json={"email": owner.email, "password": WRONG},
                headers={**ORIGIN, "X-Forwarded-For": f"8.8.8.{i}"},
            )
    assert (await pair_state(db, owner.id, ATTACKER))[1] is not None


async def test_ipv6_addresses_in_one_slash_64_share_a_lock(client, user, db):
    owner = await user()
    prefix = "2001:db8:aaaa:1::"
    for i in range(1, 7):
        async with at(f"{prefix}{i:x}") as c:
            resp = await post_login(c, owner.email, WRONG)
            assert resp.status_code == 401
        count, locked = await pair_state(db, owner.id, f"{prefix}{i:x}")
        assert count == min(i, 5) or i == 6
        assert (locked is not None) == (i >= 5)
    # Another /64 and an IPv4 address are unaffected.
    async with at("2001:db8:aaaa:2::1") as other, at(OWNER) as v4:
        assert (await post_login(other, owner.email, owner.raw_password)).status_code == 200
        assert (await post_login(v4, owner.email, owner.raw_password)).status_code == 200
    assert await pair_state(db, owner.id, "2001:db8:aaaa:2::1") == (0, None)


async def test_ipv4_mapped_address_shares_the_bucket_of_its_ipv4_form(client, user, db):
    owner = await user()
    async with at(f"::ffff:{ATTACKER}") as mapped:
        await post_login(mapped, owner.email, WRONG)
    async with at(ATTACKER) as plain:
        await post_login(plain, owner.email, WRONG)
    assert (await pair_state(db, owner.id, ATTACKER))[0] == 2
    assert login_svc.ip_digest(f"::ffff:{ATTACKER}") == login_svc.ip_digest(ATTACKER)


def test_normalize_client():
    from app.core.client_ip import normalize_client

    assert normalize_client("203.0.113.5") == "203.0.113.5"
    assert normalize_client("::ffff:203.0.113.5") == "203.0.113.5"
    assert normalize_client("2001:db8:1:2:3:4:5:6") == "2001:db8:1:2::/64"
    assert normalize_client("unknown") == "unknown"
