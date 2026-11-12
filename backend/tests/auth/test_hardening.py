"""Review fixes: atomic failure counting, rate limits and locks on TOTP management, lock policy,
argon2 off the event loop, TOTP secret never stored in plaintext, read-scope preview routes."""

import asyncio
import datetime as dt
import threading
import time
import uuid
from collections.abc import AsyncIterator

import httpx
import pyotp
import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core import passwords, totp
from app.core.config import settings
from app.core.database import get_db
from app.core.passwords import hash_password
from app.core.ratelimit import limiter
from app.main import app
from app.models.audit import AuditLog
from app.models.user import LoginFailure, User
from app.services.auth.login import ip_digest
from tests.auth.conftest import ORIGIN, TEST_CLIENT_IP, pair_state, post_login

PASSWORD = "correct-horse-battery"
WRONG = "definitely-wrong-password"


# ---- real concurrency: separate sessions and connections, committed rows --------------------


@pytest_asyncio.fixture
async def committed(
    engine: AsyncEngine,
) -> AsyncIterator[tuple[httpx.AsyncClient, User, async_sessionmaker[AsyncSession]]]:
    """A committed user and a client whose every request gets its own session and connection."""
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def per_request_session() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    app.dependency_overrides[get_db] = per_request_session
    async with maker() as s:
        owner = User(
            id=str(uuid.uuid4()),
            email=f"concurrent-{uuid.uuid4().hex[:8]}@example.test",
            password_hash=hash_password(PASSWORD),
            display_name="Concurrent",
        )
        s.add(owner)
        await s.commit()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://test", headers=ORIGIN
    ) as c:
        yield c, owner, maker
    app.dependency_overrides.pop(get_db, None)
    async with maker() as s:
        await s.execute(delete(AuditLog).where(AuditLog.user_id == owner.id))
        await s.execute(delete(User).where(User.id == owner.id))
        await s.execute(delete(AuditLog).where(AuditLog.actor_email == owner.email))
        await s.commit()


async def _state(maker, user_id: str) -> tuple[int, dt.datetime | None, dict[str, int]]:
    async with maker() as s:
        row = (await s.execute(select(User).where(User.id == user_id))).scalar_one()
        counts = dict(
            (
                await s.execute(
                    select(AuditLog.action, func.count())
                    .where(AuditLog.user_id == user_id)
                    .group_by(AuditLog.action)
                )
            ).all()
        )
        pair = (
            await s.execute(
                select(LoginFailure.failed_count, LoginFailure.locked_until).where(
                    LoginFailure.user_id == user_id, LoginFailure.ip_hash == ip_digest(TEST_CLIENT_IP)
                )
            )
        ).first()
        assert row.failed_login_count == pair[0]  # one client only: pair and account counts agree
        return pair[0], pair[1], counts


async def test_parallel_wrong_passwords_are_all_counted_then_locked(committed):
    client, owner, maker = committed
    results = await asyncio.gather(*[post_login(client, owner.email, WRONG) for _ in range(8)])
    assert [r.status_code for r in results] == [401] * 8
    count, locked_until, actions = await _state(maker, owner.id)
    # Five attempts were evaluated and counted; the other three met the lock.
    assert count == 5
    assert locked_until is not None
    assert actions["auth.login_failed"] == 5
    assert actions["auth.login_locked"] == 3
    assert actions["auth.lockout"] == 1
    # And the right password is refused while locked.
    assert (await post_login(client, owner.email, PASSWORD)).status_code == 401


async def test_parallel_attempts_from_two_clients_are_counted_per_client(committed):
    _, owner, maker = committed
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("203.0.113.50", 1)),
            base_url="https://test",
            headers=ORIGIN,
        ) as attacker,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("198.51.100.7", 1)),
            base_url="https://test",
            headers=ORIGIN,
        ) as home,
    ):
        results = await asyncio.gather(
            *[post_login(attacker, owner.email, WRONG) for _ in range(7)],
            *[post_login(home, owner.email, WRONG) for _ in range(2)],
        )
        assert [r.status_code for r in results] == [401] * 9
        async with maker() as s:
            counts = {
                ip: (
                    await s.execute(
                        select(LoginFailure.failed_count, LoginFailure.locked_until).where(
                            LoginFailure.user_id == owner.id, LoginFailure.ip_hash == ip_digest(ip)
                        )
                    )
                ).one()
                for ip in ("203.0.113.50", "198.51.100.7")
            }
            account = (
                await s.execute(select(User.failed_login_count).where(User.id == owner.id))
            ).scalar_one()
        assert counts["203.0.113.50"][0] == 5 and counts["203.0.113.50"][1] is not None
        assert counts["198.51.100.7"] == (2, None)
        assert account == 7  # 5 counted from the attacker + 2 from home; two attacker attempts met the lock
        assert (await post_login(home, owner.email, PASSWORD)).status_code == 200


async def test_parallel_wrong_totp_codes_are_all_counted_then_locked(committed):
    client, owner, maker = committed
    secret = totp.new_secret()
    async with maker() as s:
        row = (await s.execute(select(User).where(User.id == owner.id))).scalar_one()
        row.totp_secret_enc = totp.encrypt_secret(secret)
        row.totp_enabled_at = dt.datetime.now(dt.UTC)
        await s.commit()
    assert (await post_login(client, owner.email, PASSWORD)).json() == {"status": "totp_required"}
    wrong = "000000" if pyotp.TOTP(secret).now() != "000000" else "111111"
    results = await asyncio.gather(
        *[client.post("/api/auth/totp", json={"code": wrong}, headers=ORIGIN) for _ in range(8)]
    )
    assert [r.status_code for r in results] == [401] * 8
    count, locked_until, actions = await _state(maker, owner.id)
    assert count == 5
    assert locked_until is not None
    assert actions["auth.totp_failed"] == 5
    assert actions["auth.login_locked"] == 3
    # The correct code does not get through a lock.
    ok = await client.post("/api/auth/totp", json={"code": pyotp.TOTP(secret).now()}, headers=ORIGIN)
    assert ok.status_code == 401


async def test_parallel_valid_totp_code_is_accepted_once(committed):
    client, owner, maker = committed
    secret = totp.new_secret()
    async with maker() as s:
        row = (await s.execute(select(User).where(User.id == owner.id))).scalar_one()
        row.totp_secret_enc = totp.encrypt_secret(secret)
        row.totp_enabled_at = dt.datetime.now(dt.UTC)
        await s.commit()
    await post_login(client, owner.email, PASSWORD)
    code = pyotp.TOTP(secret).now()
    results = await asyncio.gather(
        *[client.post("/api/auth/totp", json={"code": code}, headers=ORIGIN) for _ in range(4)]
    )
    assert sorted(r.status_code for r in results).count(200) == 1


# ---- item 2: rate limit and lock on TOTP management ---------------------------------------


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/auth/totp/setup", {"password": WRONG}),
        ("/api/auth/totp/enable", {"code": "000000"}),
        ("/api/auth/totp/disable", {"password": WRONG, "code": "000000"}),
    ],
)
async def test_totp_management_is_rate_limited(auth_client, path, body):
    limiter.enabled = True
    limiter.reset()
    codes = [(await auth_client.post(path, json=body)).status_code for _ in range(11)]
    assert codes[10] == 429
    assert 429 not in codes[:10]


async def test_locked_account_refuses_setup_even_with_correct_password(auth_client, db):
    owner = auth_client.user
    for _ in range(5):
        assert (await auth_client.post("/api/auth/totp/setup", json={"password": WRONG})).status_code == 401
    await db.refresh(owner)
    count, locked_until = await pair_state(db, owner.id)
    assert count == 5 and locked_until is not None
    resp = await auth_client.post("/api/auth/totp/setup", json={"password": owner.raw_password})
    assert resp.status_code == 401
    await db.refresh(owner)
    assert owner.totp_secret_enc is None
    # The existing session keeps working: a lock only delays new logins.
    assert (await auth_client.get("/api/auth/me")).status_code == 200


async def test_reauth_attempts_are_serialised_and_counted(committed):
    """Parallel wrong-password setup calls from one session must all be counted."""
    client, owner, maker = committed
    assert (await post_login(client, owner.email, PASSWORD)).status_code == 200
    results = await asyncio.gather(
        *[client.post("/api/auth/totp/setup", json={"password": WRONG}) for _ in range(7)]
    )
    assert [r.status_code for r in results] == [401] * 7
    count, locked_until, actions = await _state(maker, owner.id)
    assert count == 5 and locked_until is not None
    assert actions["auth.reauth_failed"] == 5


# ---- item 3: wrong TOTP code counts everywhere -------------------------------------------


async def test_wrong_code_on_disable_is_a_failure(clock, auth_client, db):
    owner = auth_client.user
    secret = (await auth_client.post("/api/auth/totp/setup", json={"password": owner.raw_password})).json()[
        "secret"
    ]
    enable = await auth_client.post(
        "/api/auth/totp/enable", json={"code": pyotp.TOTP(secret).at(int(clock.now.timestamp()))}
    )
    assert enable.status_code == 200
    for _ in range(5):
        resp = await auth_client.post(
            "/api/auth/totp/disable", json={"password": owner.raw_password, "code": "000000"}
        )
        assert resp.status_code == 401
    count, locked_until = await pair_state(db, owner.id)
    assert count == 5
    assert locked_until is not None
    actions = (await db.execute(select(AuditLog.action).where(AuditLog.user_id == owner.id))).scalars().all()
    assert actions.count("auth.totp_failed") == 5
    assert owner.totp_enabled_at is not None


async def test_wrong_code_on_enable_is_a_failure(auth_client, db):
    owner = auth_client.user
    await auth_client.post("/api/auth/totp/setup", json={"password": owner.raw_password})
    assert (await auth_client.post("/api/auth/totp/enable", json={"code": "000000"})).status_code == 401
    await db.refresh(owner)
    assert owner.failed_login_count == 1
    actions = (await db.execute(select(AuditLog.action).where(AuditLog.user_id == owner.id))).scalars().all()
    assert "auth.totp_failed" in actions


# ---- item 4: lock policy ------------------------------------------------------------------


async def test_lock_never_exceeds_fifteen_minutes(client, user, db, clock):
    owner = await user()
    for _ in range(5):
        await post_login(client, owner.email, WRONG)
    for _ in range(4):
        clock.advance(minutes=16)
        await post_login(client, owner.email, WRONG)
        count, locked_until = await pair_state(db, owner.id)
        assert locked_until == clock.now + dt.timedelta(minutes=15)
    assert count == 9


async def test_failure_counter_forgotten_after_24_hours(client, user, db, clock):
    owner = await user()
    for _ in range(3):
        await post_login(client, owner.email, WRONG)
    clock.advance(hours=23)
    await post_login(client, owner.email, WRONG)
    assert await pair_state(db, owner.id) == (4, None)
    clock.advance(hours=25)
    await post_login(client, owner.email, WRONG)
    assert await pair_state(db, owner.id) == (1, None)


async def test_lock_does_not_end_existing_sessions(auth_client, client, db):
    owner = auth_client.user
    for _ in range(5):
        await post_login(client, owner.email, WRONG)
    assert (await pair_state(db, owner.id))[1] is not None
    assert (await auth_client.get("/api/auth/me")).status_code == 200


# ---- item 5: argon2 off the event loop, bounded --------------------------------------------


async def test_password_verification_runs_in_a_worker_thread(monkeypatch):
    seen: list[int] = []
    real = passwords.verify_password

    def spy(h: str, p: str) -> bool:
        seen.append(threading.get_ident())
        return real(h, p)

    monkeypatch.setattr(passwords, "verify_password", spy)
    assert await passwords.verify_password_async(passwords.DUMMY_HASH, "x") is False
    assert seen and seen[0] != threading.get_ident()


async def test_hashing_concurrency_is_bounded(monkeypatch):
    running = 0
    peak = 0
    lock = threading.Lock()

    def slow(h: str, p: str) -> bool:
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with lock:
            running -= 1
        return False

    monkeypatch.setattr(passwords, "verify_password", slow)
    await asyncio.gather(*[passwords.verify_password_async(passwords.DUMMY_HASH, "x") for _ in range(16)])
    assert 1 < peak <= passwords.MAX_CONCURRENT_HASHES


async def test_event_loop_stays_responsive_during_hashing():
    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.005)
            ticks += 1

    task = asyncio.create_task(ticker())
    await asyncio.gather(*[passwords.verify_password_async(passwords.DUMMY_HASH, "x") for _ in range(2)])
    task.cancel()
    assert ticks >= 3


# ---- item 6: TOTP secret never stored unencrypted -----------------------------------------


@pytest.mark.parametrize("bad_key", ["", " ", ",", " , ,", "not-a-fernet-key"])
async def test_setup_refused_with_unusable_encryption_key(auth_client, db, monkeypatch, bad_key):
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", bad_key)
    resp = await auth_client.post("/api/auth/totp/setup", json={"password": auth_client.user.raw_password})
    assert resp.status_code == 503
    await db.refresh(auth_client.user)
    assert auth_client.user.totp_secret_enc is None


@pytest.mark.parametrize("bad_key", ["", ",", "garbage"])
def test_encrypt_secret_never_returns_plaintext(monkeypatch, bad_key):
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", bad_key)
    with pytest.raises(totp.TotpUnavailableError):
        totp.encrypt_secret("JBSWY3DPEHPK3PXP")


def test_decrypt_with_malformed_key_does_not_raise(monkeypatch):
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", "garbage")
    assert totp.decrypt_secret("enc:v1:abc") == ""


# ---- preview routes parse untrusted files, so they need the write scope --------------------

CSV = b"Date;Text;Amount\n2030-01-01;Shop;-1.00\n"


async def test_read_key_cannot_call_the_import_previews_but_write_can(agent_client):
    reader = await agent_client("read")
    files = {"file": ("x.csv", CSV, "text/csv")}
    assert (await reader.post("/api/agent/imports/preview", files=files)).status_code == 403
    broker = await reader.post("/api/agent/portfolio/imports/preview", files=files, data={"account_id": "x"})
    assert broker.status_code == 403
    writer = await agent_client("write")
    assert (await writer.post("/api/agent/imports/preview", files=files)).status_code == 200


async def test_preview_still_refuses_ingest_and_missing_keys(agent_client, client):
    ingest = await agent_client("ingest")
    files = {"file": ("x.csv", CSV, "text/csv")}
    assert (await ingest.post("/api/agent/imports/preview", files=files)).status_code == 403
    assert (await client.post("/api/agent/imports/preview", files=files)).status_code == 401


async def test_read_key_still_cannot_use_other_post_routes(agent_client):
    c = await agent_client("read")
    assert (await c.post("/api/agent/imports", data={})).status_code == 403
    assert (await c.post("/api/agent/rules", json={})).status_code == 403
