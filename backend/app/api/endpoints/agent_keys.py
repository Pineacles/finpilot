"""Agent key management. Session auth only: no key can list, create or revoke keys."""

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import current_session
from app.core import clock
from app.core.database import get_db
from app.core.tokens import is_uuid
from app.models.enums import ActorKind
from app.schemas.agent import AuditEntry, Page
from app.schemas.auth import AgentKeyCreate, AgentKeyCreated, AgentKeyOut
from app.services.actor import Actor
from app.services.agent import feed, limits
from app.services.auth import agent_keys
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
    offset: int = Query(default=0, ge=0),
    ctx: SessionContext = Depends(current_session),
    db: AsyncSession = Depends(get_db),
) -> Page[AuditEntry]:
    """What agents changed for the signed-in user (the same feed as `GET /api/agent/audit`)."""
    return await feed.list_activity(
        db, ctx.user.id, since=since, entity_type=entity_type, limit=limit, offset=offset
    )


@router.post("", response_model=AgentKeyCreated, status_code=201)
async def create_agent_key(
    body: AgentKeyCreate, ctx: SessionContext = Depends(current_session), db: AsyncSession = Depends(get_db)
) -> AgentKeyCreated:
    """The plain key is in this response only; afterwards just its prefix is known."""
    key, row = await agent_keys.create_key(
        db,
        _actor(ctx),
        name=body.name,
        scope=body.scope,
        ingest_source=body.ingest_source,
        expires_days=body.expires_days,
        now=clock.utcnow(),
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
