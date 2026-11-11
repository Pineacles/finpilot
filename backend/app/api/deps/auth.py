"""Authentication dependencies.

Browser routes authenticate with the session cookie (`current_user`, alias
`get_current_user`); every unsafe request is also checked against the allowed
origins there, so no cookie-authenticated route can skip the CSRF check.
Agent routes authenticate with `X-API-Key` and a scope (`require_key`, `require_ingest`).
"""

from collections.abc import Awaitable, Callable

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.client_ip import get_client_ip
from app.core.csrf import SAFE_METHODS, check_origin
from app.core.database import get_db
from app.models.agent_key import AgentKey
from app.models.enums import ActorKind, AgentScope, SessionState
from app.models.user import User
from app.services.actor import Actor
from app.services.auth import agent_keys, sessions
from app.services.auth.sessions import SessionContext

_UNAUTHENTICATED = HTTPException(status_code=401, detail="Not authenticated")


async def _cookie_session(request: Request, db: AsyncSession, state: SessionState) -> SessionContext:
    ctx = await sessions.lookup_session(db, sessions.request_cookie_token(request), (state,))
    if ctx is None:
        raise _UNAUTHENTICATED
    check_origin(request)
    return ctx


async def current_session(request: Request, db: AsyncSession = Depends(get_db)) -> SessionContext:
    """User and session of a fully signed-in (`active`) cookie session."""
    return await _cookie_session(request, db, SessionState.ACTIVE)


async def pending_session(request: Request, db: AsyncSession = Depends(get_db)) -> SessionContext:
    """Session that passed the password step and waits for the TOTP step (`mfa_pending`)."""
    return await _cookie_session(request, db, SessionState.MFA_PENDING)


async def current_user(ctx: SessionContext = Depends(current_session)) -> User:
    return ctx.user


# Public dependency name used by every browser router.
get_current_user = current_user


async def _key_from_header(request: Request, db: AsyncSession, x_api_key: str | None) -> AgentKey:
    row = await agent_keys.authenticate_key(db, x_api_key, clock.utcnow(), get_client_ip(request)[:45])
    if row is None:
        raise HTTPException(status_code=401, detail="Invalid API key")
    request.state.agent_key_id = row.id
    return row


def _scope_allows(key_scope: str, needed: AgentScope) -> bool:
    """write includes read; ingest keys are never accepted for read or write."""
    if needed == AgentScope.READ:
        return key_scope in (AgentScope.READ, AgentScope.WRITE)
    return key_scope == needed


def require_key(scope: AgentScope) -> Callable[..., Awaitable[AgentKey]]:
    """Dependency factory: a valid key whose scope covers `scope` (401 unknown, 403 too weak)."""

    async def dependency(
        request: Request,
        x_api_key: str | None = Header(default=None),
        db: AsyncSession = Depends(get_db),
    ) -> AgentKey:
        row = await _key_from_header(request, db, x_api_key)
        if not _scope_allows(row.scope, scope):
            raise HTTPException(status_code=403, detail="API key scope does not allow this request")
        return row

    return dependency


def require_ingest(source: str) -> Callable[..., Awaitable[AgentKey]]:
    """Dependency factory for ingest routes: only an `ingest` key bound to `source`."""

    async def dependency(
        request: Request,
        x_api_key: str | None = Header(default=None),
        db: AsyncSession = Depends(get_db),
    ) -> AgentKey:
        row = await _key_from_header(request, db, x_api_key)
        if row.scope != AgentScope.INGEST or row.ingest_source != source:
            raise HTTPException(status_code=403, detail="API key scope does not allow this request")
        return row

    return dependency


async def require_ingest_key(
    request: Request,
    x_api_key: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> AgentKey:
    """Ingest routes whose source is bound to the key itself: any valid `ingest` key (a read or
    write key is refused). The route checks the key's `ingest_source` against what it serves."""
    row = await _key_from_header(request, db, x_api_key)
    if row.scope != AgentScope.INGEST or row.ingest_source is None:
        raise HTTPException(status_code=403, detail="API key scope does not allow this request")
    return row


async def get_user_by_api_key(
    request: Request,
    x_api_key: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Agent routes: GET/HEAD need a `read` (or `write`) key, every other method a `write` key."""
    needed = AgentScope.READ if request.method in SAFE_METHODS else AgentScope.WRITE
    row = await _key_from_header(request, db, x_api_key)
    if not _scope_allows(row.scope, needed):
        raise HTTPException(status_code=403, detail="API key scope does not allow this request")
    user = await db.get(User, row.user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid API key")
    return user


async def get_user_by_api_key_read(
    request: Request,
    x_api_key: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Explicit read-scope marker for routes that use POST only to carry a body (previews):
    a `read` (or `write`) key is enough whatever the method. Use it only on routes that
    change nothing."""
    row = await _key_from_header(request, db, x_api_key)
    if not _scope_allows(row.scope, AgentScope.READ):
        raise HTTPException(status_code=403, detail="API key scope does not allow this request")
    user = await db.get(User, row.user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid API key")
    return user


async def current_actor(
    request: Request,
    x_api_key: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> Actor:
    """The caller as an audit actor: an agent key when `X-API-Key` is sent (scope by method),
    otherwise the signed-in user's cookie session."""
    if x_api_key is not None:
        needed = AgentScope.READ if request.method in SAFE_METHODS else AgentScope.WRITE
        row = await _key_from_header(request, db, x_api_key)
        if not _scope_allows(row.scope, needed):
            raise HTTPException(status_code=403, detail="API key scope does not allow this request")
        return agent_keys.actor_for_key(row)
    ctx = await _cookie_session(request, db, SessionState.ACTIVE)
    return Actor(kind=ActorKind.USER, user_id=ctx.user.id)


async def agent_key_or_session(
    request: Request,
    x_api_key: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Any valid agent key (every scope) or any active cookie session. For read-only reference routes."""
    if x_api_key is not None:
        await _key_from_header(request, db, x_api_key)
        return
    await _cookie_session(request, db, SessionState.ACTIVE)
