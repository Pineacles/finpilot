"""Shared test fixtures.

DB tests run against a real Postgres selected by `TEST_DATABASE_URL` (see
tests/README.md). Pure unit tests never request `db`, so they run without it.

Isolation model: one connection per test with an outer transaction, and an
`AsyncSession` joined in `create_savepoint` mode. Code under test may call
`commit()`: that only releases a savepoint, and the outer transaction is rolled
back when the test ends.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from alembic import command
from app.core.config import settings
from app.models.user import User
from tests.fixtures.users import ensure_user

MISSING_URL_MESSAGE = (
    "TEST_DATABASE_URL is not set. DB tests need the Postgres test database:\n"
    "  docker compose -f docker-compose.test.yml up -d\n"
    "  export TEST_DATABASE_URL=postgresql+asyncpg://finpilot_test:finpilot_test@127.0.0.1:55432/finpilot_test\n"
    "then run `cd backend && python -m pytest tests -q`."
)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark every test that (transitively) uses the database fixture as `db`."""
    for item in items:
        fixtures = getattr(item, "fixturenames", ())
        if "db" in fixtures:
            item.add_marker(pytest.mark.db)


def _test_database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.fail(MISSING_URL_MESSAGE, pytrace=False)
    return url


BACKEND_DIR = Path(__file__).resolve().parent.parent


def alembic_config(connection: Connection) -> Config:
    """Alembic config that runs on an already open connection (see alembic/env.py)."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes["connection"] = connection
    return cfg


def _alembic_upgrade_head(connection: Connection) -> None:
    command.upgrade(alembic_config(connection), "head")


@pytest_asyncio.fixture(scope="session")
async def engine() -> AsyncIterator[AsyncEngine]:
    eng = create_async_engine(_test_database_url(), hide_parameters=True)
    async with eng.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(_alembic_upgrade_head)
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def db(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    async with engine.connect() as conn:
        outer = await conn.begin()
        session = AsyncSession(
            bind=conn,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
        )
        try:
            yield session
        finally:
            await session.close()
            if outer.is_active:
                await outer.rollback()


@pytest_asyncio.fixture
async def user_id(db: AsyncSession) -> str:
    """Id of a persisted user. Foreign keys are enforced, so the row must exist."""
    return (await ensure_user(db, "00000000-0000-4000-8000-000000000001")).id


UserFactory = Callable[..., Awaitable[User]]


@pytest_asyncio.fixture
async def user(db: AsyncSession) -> UserFactory:
    """Factory: `await user()` creates and returns a persisted user.

    The returned object carries `raw_password` and `raw_api_key` (plain,
    test-only attributes) so tests can authenticate as that user.
    """
    from app.core.security import api_key_digest, generate_api_key, hash_password
    from app.models.agent_key import AgentKey

    async def make(
        email: str | None = None,
        password: str = "test-password-1",
        display_name: str = "Test User",
        **fields: object,
    ) -> User:
        raw_key = generate_api_key()
        row = User(
            id=str(uuid.uuid4()),
            email=email or f"user-{uuid.uuid4().hex[:8]}@example.test",
            password_hash=hash_password(password),
            display_name=display_name,
            **fields,
        )
        db.add(row)
        await db.flush()
        db.add(
            AgentKey(
                user_id=row.id,
                name="test",
                prefix=raw_key[:8],
                key_hash=api_key_digest(raw_key),
                scope="write",
            )
        )
        await db.flush()
        row.raw_password = password  # type: ignore[attr-defined]
        row.raw_api_key = raw_key  # type: ignore[attr-defined]
        return row

    return make


def _make_client(db: AsyncSession, headers: dict[str, str] | None = None) -> httpx.AsyncClient:
    from app.core.database import get_db
    from app.main import app

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        yield db

    app.dependency_overrides[get_db] = override_get_db
    # Lifespan is not run (ASGITransport does not send lifespan events), so no
    # scheduler or background job starts.
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers=headers or {},
    )


@pytest_asyncio.fixture
async def client(db: AsyncSession) -> AsyncIterator[httpx.AsyncClient]:
    from app.main import app

    async with _make_client(db) as c:
        yield c
    app.dependency_overrides.pop(_get_db_dependency(), None)


def _get_db_dependency() -> Callable[..., object]:
    from app.core.database import get_db

    return get_db


@pytest_asyncio.fixture
async def auth_client(
    db: AsyncSession, user: UserFactory, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[httpx.AsyncClient]:
    """Client logged in as a fresh user (`auth_client.user`).

    TODO(P1-07): switch to a session cookie plus Origin header when the auth
    redesign lands. Until then it sends a JWT bearer token.
    """
    from app.core.security import create_access_token

    if len(settings.SECRET_KEY) < 32:
        monkeypatch.setattr(settings, "SECRET_KEY", "t" * 48)
    owner = await user()
    headers = {
        "Authorization": f"Bearer {create_access_token(owner.id)}",
        "Origin": "http://localhost:3000",
    }
    async with _make_client(db, headers) as c:
        c.user = owner  # type: ignore[attr-defined]
        yield c
    from app.main import app

    app.dependency_overrides.pop(_get_db_dependency(), None)


@pytest_asyncio.fixture
async def agent_client(
    db: AsyncSession, user: UserFactory
) -> AsyncIterator[Callable[..., Awaitable[httpx.AsyncClient]]]:
    """Factory: `await agent_client(scope)` returns a client using the agent API key.

    TODO(P1-07): `scope` is ignored until agent keys carry scopes.
    """
    opened: list[httpx.AsyncClient] = []

    async def make(scope: str | None = None) -> httpx.AsyncClient:
        owner = await user()
        c = _make_client(db, {"X-API-Key": owner.raw_api_key})  # type: ignore[attr-defined]
        c.user = owner  # type: ignore[attr-defined]
        opened.append(c)
        return c

    yield make
    for c in opened:
        await c.aclose()
    from app.main import app

    app.dependency_overrides.pop(_get_db_dependency(), None)
