"""The test harness itself: isolation between tests and the HTTP client."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import func, select

from app.models.user import User

pytestmark = pytest.mark.db

_EMAIL = "harness-probe@example.test"


async def _count_probe(db) -> int:
    return (await db.execute(select(func.count()).select_from(User).where(User.email == _EMAIL))).scalar_one()


async def test_db_fixture_rolls_back(db, user) -> None:
    """First half: insert a row. Second test must not see it."""
    await user(email=_EMAIL)
    assert await _count_probe(db) == 1


async def test_row_from_previous_test_is_gone(db) -> None:
    assert await _count_probe(db) == 0


async def test_commit_inside_test_is_rolled_back(db, user) -> None:
    await user(email=_EMAIL)
    await db.commit()
    assert await _count_probe(db) == 1


async def test_commit_did_not_leak(db) -> None:
    assert await _count_probe(db) == 0


async def test_client_reaches_health(client: httpx.AsyncClient) -> None:
    resp = await client.get("/health")
    assert resp.status_code == 200


async def test_auth_client_is_authenticated(auth_client: httpx.AsyncClient) -> None:
    resp = await auth_client.get("/api/transactions")
    assert resp.status_code != 401
