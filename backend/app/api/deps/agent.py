"""Dependencies of the agent API (`/api/agent/*`): authorize, rate limit, build the context.

Every agent route names its scope explicitly with one of these two dependencies, never by
the HTTP method: `agent_read` accepts a `read` or `write` key, `agent_write` needs a `write` key
(and reads the optional `Idempotency-Key`). An `ingest` key is accepted by neither. A key
that is valid but too weak gets 403.
"""

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import authenticate_scope
from app.core.database import get_db
from app.models.enums import AgentScope
from app.services.agent import limits, ratelimit
from app.services.agent.context import AgentContext
from app.services.auth import agent_keys

_PRINTABLE = range(0x21, 0x7F)


def _idempotency_key(raw: str | None) -> str | None:
    if raw is None:
        return None
    if not raw or len(raw) > limits.IDEMPOTENCY_KEY_MAX or any(ord(c) not in _PRINTABLE for c in raw):
        raise HTTPException(
            status_code=422,
            detail=f"Idempotency-Key must be 1 to {limits.IDEMPOTENCY_KEY_MAX} printable ASCII characters",
        )
    return raw


async def _context(
    request: Request, db: AsyncSession, x_api_key: str | None, scope: AgentScope, idempotency: str | None
) -> AgentContext:
    row = await authenticate_scope(request, db, x_api_key, scope)
    bucket = "write" if scope == AgentScope.WRITE else "read"
    try:
        ratelimit.check(row.id, bucket)
    except ratelimit.RateLimited as exc:
        raise HTTPException(
            status_code=429, detail="Too many requests", headers={"Retry-After": str(exc.retry_after)}
        ) from exc
    return AgentContext(
        actor=agent_keys.actor_for_key(row),
        key_id=row.id,
        key_name=row.name,
        scope=row.scope,
        method=request.method,
        path=request.url.path,
        idempotency_key=_idempotency_key(idempotency),
    )


async def agent_read(
    request: Request,
    x_api_key: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> AgentContext:
    """A `read` or `write` key; counts against the read bucket."""
    return await _context(request, db, x_api_key, AgentScope.READ, None)


async def agent_write(
    request: Request,
    x_api_key: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> AgentContext:
    """A `write` key; counts against the write bucket; carries the optional `Idempotency-Key`."""
    return await _context(request, db, x_api_key, AgentScope.WRITE, idempotency_key)


# What the docs and the tests read from a route's dependencies: the scope a dependency stands for.
agent_read.agent_scope = "read"  # type: ignore[attr-defined]
agent_write.agent_scope = "write"  # type: ignore[attr-defined]
