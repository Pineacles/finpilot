"""`Idempotency-Key` for agent writes.

A write that carries the header is performed once per key and request: the first call stores its
answer in the same transaction as the change, a repeat within 24 hours returns that answer without
changing anything, and the same key with another request is refused (409). Only sha256 hashes of the
key and of the request are stored. Writes without the header are not deduplicated.
"""

import datetime as dt
import hashlib
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.errors import Conflict
from app.models.agent_key import AgentIdempotency
from app.services.agent import limits
from app.services.agent.context import AgentContext


def key_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


async def _attempt(
    db: AsyncSession, produce: Callable[[], Awaitable[BaseModel | dict[str, Any]]]
) -> dict[str, Any]:
    """All or nothing: a failure inside `produce` undoes everything it flushed."""
    async with db.begin_nested():
        return dict(jsonable_encoder(await produce()))


async def run_once(
    db: AsyncSession,
    ctx: AgentContext,
    fingerprint: str,
    produce: Callable[[], Awaitable[BaseModel | dict[str, Any]]],
) -> dict[str, Any]:
    """Run `produce` (a service call that does not commit) and commit its change together with the
    stored answer. With a repeated key the stored answer comes back and `produce` does not run."""
    if ctx.idempotency_key is None:
        result = await _attempt(db, produce)
        await db.commit()
        return result
    hashed = key_hash(ctx.idempotency_key)
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"{ctx.key_id}:{hashed}"}
    )
    now = clock.utcnow()
    horizon = now - dt.timedelta(hours=limits.IDEMPOTENCY_HOURS)
    await db.execute(delete(AgentIdempotency).where(AgentIdempotency.created_at < horizon))
    row = (
        await db.execute(
            select(AgentIdempotency).where(
                AgentIdempotency.agent_key_id == ctx.key_id, AgentIdempotency.key_hash == hashed
            )
        )
    ).scalar_one_or_none()
    if row is not None:
        if row.request_hash != fingerprint:
            raise Conflict("This Idempotency-Key was already used for a different request")
        return dict(row.response)
    result = await _attempt(db, produce)
    db.add(
        AgentIdempotency(
            user_id=ctx.user_id,
            agent_key_id=ctx.key_id,
            key_hash=hashed,
            request_hash=fingerprint,
            response=result,
            created_at=now,
        )
    )
    await db.commit()
    return dict(result)


async def run_committing(
    db: AsyncSession,
    ctx: AgentContext,
    fingerprint: str,
    produce: Callable[[], Awaitable[BaseModel | dict[str, Any]]],
) -> dict[str, Any]:
    """Like `run_once` for operations that commit and audit themselves (statement and broker imports,
    their undo, the mail poll). The answer is stored right after; a crash between the two lets a
    retry run the operation again, which those operations tolerate (a repeated file adds nothing)."""
    if ctx.idempotency_key is None:
        return dict(jsonable_encoder(await produce()))
    hashed = key_hash(ctx.idempotency_key)
    now = clock.utcnow()
    row = (
        await db.execute(
            select(AgentIdempotency).where(
                AgentIdempotency.agent_key_id == ctx.key_id,
                AgentIdempotency.key_hash == hashed,
                AgentIdempotency.created_at >= now - dt.timedelta(hours=limits.IDEMPOTENCY_HOURS),
            )
        )
    ).scalar_one_or_none()
    if row is not None:
        if row.request_hash != fingerprint:
            raise Conflict("This Idempotency-Key was already used for a different request")
        return dict(row.response)
    result = dict(jsonable_encoder(await produce()))
    await db.execute(
        delete(AgentIdempotency).where(
            AgentIdempotency.agent_key_id == ctx.key_id, AgentIdempotency.key_hash == hashed
        )
    )
    db.add(
        AgentIdempotency(
            user_id=ctx.user_id,
            agent_key_id=ctx.key_id,
            key_hash=hashed,
            request_hash=fingerprint,
            response=result,
            created_at=now,
        )
    )
    await db.commit()
    return result
