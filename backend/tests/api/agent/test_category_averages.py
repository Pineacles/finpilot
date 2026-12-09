"""GET /api/agent/category-averages: the same numbers as the dashboard route."""

from __future__ import annotations

import datetime as dt

import httpx
import pytest

from app.main import app
from app.services import category_averages
from tests.services.test_category_averages import _world

TODAY = dt.date(2026, 11, 12)


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    async def fake(db, user_id):
        return TODAY

    monkeypatch.setattr(category_averages, "user_today", fake)


async def test_agent_route_matches_the_dashboard(db, auth_client, key_for):
    await _world(db, auth_client.user.id)
    agent = await key_for(auth_client.user, "read")
    a = (await agent.get("/api/agent/category-averages", params={"months": 3})).json()
    d = (await auth_client.get("/api/dashboard/stats/category-averages", params={"months": 3})).json()
    assert a == d
    default = (await agent.get("/api/agent/category-averages")).json()
    assert default["months"] == 6


async def test_agent_route_needs_a_key_and_validates(db, auth_client, key_for):
    anonymous = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test")
    assert (await anonymous.get("/api/agent/category-averages")).status_code in (401, 403)
    await anonymous.aclose()
    agent = await key_for(auth_client.user, "read")
    assert (await agent.get("/api/agent/category-averages", params={"months": 40})).status_code == 422
