"""Agent API: the audit feed of what agents changed, and the machine-readable reference."""

import datetime as dt
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request

from app.api.endpoints.agent._common import Db, Paging, Read
from app.schemas.agent import AuditEntry, Page
from app.services import docs_service
from app.services.agent import feed

router = APIRouter(tags=["agent-meta"])

# The route table is fixed once the app has started, so the document is built once per app.
_cache: dict[int, dict[str, Any]] = {}


@router.get("/audit", response_model=Page[AuditEntry], summary="What agents changed")
async def get_audit(
    ctx: Read,
    db: Db,
    page: Paging,
    since: Annotated[
        dt.datetime | None, Query(description="Only changes from this instant (ISO 8601)")
    ] = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
) -> Page[AuditEntry]:
    """Every write an agent key made for this user, newest first (time, then id): the agent key id
    and name, what changed (`action`, entity) and the before and after of the changed fields."""
    return await feed.list_activity(
        db,
        ctx.user_id,
        since=since,
        entity_type=entity_type,
        entity_id=entity_id,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/docs", summary="Machine-readable reference of this API")
async def get_docs(request: Request, ctx: Read) -> dict[str, Any]:
    """Every route with its scope, parameters and response shape, the limits, and what an assistant
    must know (sign convention, pending/booked/estimated, settlements are not spending, how review
    items are resolved). Generated from the routes."""
    key = id(request.app)
    if key not in _cache:
        _cache[key] = docs_service.render_json(request.app)
    return _cache[key]
