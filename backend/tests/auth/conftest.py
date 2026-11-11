"""Helpers for the auth tests."""

from __future__ import annotations

import datetime as dt
from typing import Any

import httpx
import pytest

from app.core.config import settings
from app.core.totp import STEP_SECONDS
from app.services.auth import agent_keys, sessions
from tests.conftest import TEST_ORIGIN

ORIGIN = {"Origin": TEST_ORIGIN}
START = dt.datetime(2030, 1, 1, 12, 0, tzinfo=dt.UTC)


class Clock:
    """Mutable test clock behind `sessions.utcnow` and `agent_keys.utcnow`."""

    def __init__(self) -> None:
        self.now = START

    def advance(self, **delta: float) -> None:
        self.now += dt.timedelta(**delta)

    def __call__(self) -> dt.datetime:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    c = Clock()
    monkeypatch.setattr(sessions, "utcnow", c)
    monkeypatch.setattr(agent_keys, "utcnow", c)
    monkeypatch.setattr("app.core.totp.current_step", lambda now=None: int(c.now.timestamp() // STEP_SECONDS))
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
