"""Agent key management. Session auth only: no key can list, create or revoke keys."""

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import current_session
from app.core import clock
from app.core.client_ip import get_client_ip
from app.core.database import get_db
from app.core.ratelimit import LOGIN_LIMIT, limiter
from app.core.tokens import is_uuid
from app.models.enums import ActorKind
from app.schemas.agent import AuditEntry, Page
from app.schemas.auth import AgentKeyCreate, AgentKeyCreated, AgentKeyOut
from app.services.actor import Actor
from app.services.agent import feed, limits
from app.services.auth import agent_keys
from app.services.auth import login as login_svc
from app.services.auth.sessions import SessionContext

router = APIRouter(prefix="/api/agent-keys", tags=["agent-keys"])


def _actor(ctx: SessionContext) -> Actor:
    return Actor(kind=ActorKind.USER, user_id=ctx.user.id)


@router.get("", response_model=list[AgentKeyOut])
async def list_agent_keys(
    ctx: SessionContext = Depends(current_session), db: AsyncSession = Depends(get_db)
) -> list[AgentKeyOut]:
    return [AgentKeyOut.model_validate(k) for k in await agent_keys.list_keys(db, ctx.user.id)]


@router.get("/activity", response_model=Page[AuditEntry])
async def agent_activity(
    since: dt.datetime | None = None,
    entity_type: str | None = None,
    limit: int = Query(default=limits.DEFAULT_PAGE_SIZE, ge=1, le=limits.MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    ctx: SessionContext = Depends(current_session),
    db: AsyncSession = Depends(get_db),
) -> Page[AuditEntry]:
    """What agents changed for the signed-in user (the same feed as `GET /api/agent/audit`)."""
    return await feed.list_activity(
        db, ctx.user.id, since=since, entity_type=entity_type, limit=limit, offset=offset
    )


@router.post("", response_model=AgentKeyCreated, status_code=201)
@limiter.limit(LOGIN_LIMIT)
async def create_agent_key(
    request: Request,
    body: AgentKeyCreate,
    ctx: SessionContext = Depends(current_session),
    db: AsyncSession = Depends(get_db),
) -> AgentKeyCreated:
    """The plain key is in this response only; afterwards just its prefix is known.

    A stolen session must not be able to mint a long-lived credential, so the password (and the
    TOTP code when enabled) is checked again on the same locked, counted path as login. Without
    an explicit expiry the key expires after 90 days."""
    now = clock.utcnow()
    ip = get_client_ip(request)
    ok = await login_svc.check_reauth_password(db, ctx.user.id, body.password, now, ip)
    if ok and ctx.user.totp_enabled_at is not None:
        ok = body.code is not None and await login_svc.verify_totp_checked(
            db, ctx.user.id, body.code, now, ip
        )
    if not ok:
        await db.commit()  # keep the failure count and audit row
        raise HTTPException(status_code=401, detail="Invalid credentials")
    key, row = await agent_keys.create_key(
        db,
        _actor(ctx),
        name=body.name,
        scope=body.scope,
        ingest_source=body.ingest_source,
        expires_days=body.expires_days or agent_keys.DEFAULT_EXPIRY_DAYS,
        now=now,
    )
    await db.commit()
    return AgentKeyCreated(**AgentKeyOut.model_validate(row).model_dump(), key=key)


@router.delete("/{key_id}", status_code=204)
async def revoke_agent_key(
    key_id: str, ctx: SessionContext = Depends(current_session), db: AsyncSession = Depends(get_db)
) -> Response:
    if not is_uuid(key_id) or not await agent_keys.revoke_key(db, _actor(ctx), key_id, clock.utcnow()):
        raise HTTPException(status_code=404, detail="Agent key not found")
    await db.commit()
    return Response(status_code=204)
