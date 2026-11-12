"""Helpers for the auth tests."""

from __future__ import annotations

import datetime as dt
from typing import Any

import httpx
import pytest

from app.core import clock as app_clock
from app.core.config import settings
from app.services.auth import sessions
from tests.conftest import TEST_ORIGIN

ORIGIN = {"Origin": TEST_ORIGIN}
START = dt.datetime(2030, 1, 1, 12, 0, tzinfo=dt.UTC)


class Clock:
    """Mutable test clock behind `app.core.clock.utcnow`."""

    def __init__(self) -> None:
        self.now = START

    def advance(self, **delta: float) -> None:
        self.now += dt.timedelta(**delta)

    def __call__(self) -> dt.datetime:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    c = Clock()
    monkeypatch.setattr(app_clock, "utcnow", c)
    return c


async def post_login(client: httpx.AsyncClient, email: str, password: str, **kwargs: Any) -> httpx.Response:
    return await client.post(
        "/api/auth/login", json={"email": email, "password": password}, headers=ORIGIN, **kwargs
    )


def session_cookie(response: httpx.Response) -> str | None:
    """Value set by the response's Set-Cookie for the session cookie name."""
    return response.cookies.get(sessions.cookie_name())


@pytest.fixture
def dev_cookie_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "COOKIE_SECURE", False)


TEST_CLIENT_IP = "127.0.0.1"  # what httpx's ASGI transport reports as the peer


async def pair_state(db: Any, user_id: str, ip: str = TEST_CLIENT_IP) -> tuple[int, dt.datetime | None]:
    """(failed count, locked_until) of one (account, client IP) pair; (0, None) when it has no row."""
    from sqlalchemy import select

    from app.models.user import LoginFailure
    from app.services.auth.login import ip_digest

    row = (
        await db.execute(
            select(LoginFailure.failed_count, LoginFailure.locked_until).where(
                LoginFailure.user_id == user_id, LoginFailure.ip_hash == ip_digest(ip)
            )
        )
    ).first()
    return (row[0], row[1]) if row else (0, None)
