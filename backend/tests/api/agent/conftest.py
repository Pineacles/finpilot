"""Fixtures of the agent API tests."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable

import httpx
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from tests.conftest import _make_client


@pytest_asyncio.fixture
async def key_for(db: AsyncSession) -> AsyncIterator[Callable[..., Awaitable[httpx.AsyncClient]]]:
    """Factory: `await key_for(user, "read")` is an agent client for an EXISTING user (for example
    `auth_client.user`), so the dashboard and the agent API can be compared on the same data."""
    from app.core.tokens import agent_key_prefix, new_agent_key, sha256_hex
    from app.models.agent_key import AgentKey
    from app.models.enums import AgentScope

    opened: list[httpx.AsyncClient] = []

    async def make(owner: User, scope: str = "read") -> httpx.AsyncClient:
        key = new_agent_key(AgentScope(scope))
        db.add(
            AgentKey(
                user_id=owner.id,
                name=f"paired-{scope}",
                prefix=agent_key_prefix(key),
                key_hash=sha256_hex(key),
                scope=scope,
            )
        )
        await db.flush()
        client = _make_client(db, {"X-API-Key": key})
        client.user = owner  # type: ignore[attr-defined]
        opened.append(client)
        return client

    yield make
    for client in opened:
        await client.aclose()
