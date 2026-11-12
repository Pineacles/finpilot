"""What agents changed: the audit rows of agent writes, for the assistant and for the user."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_key import AgentKey
from app.models.audit import AuditLog
from app.models.enums import ActorKind
from app.schemas.agent import AuditEntry, Page


async def list_activity(
    db: AsyncSession,
    user_id: str,
    *,
    since: dt.datetime | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    limit: int,
    offset: int,
) -> Page[AuditEntry]:
    """Agent writes of one user, newest first (time, then id). `since` is an instant; a date without a
    time or zone is read as UTC midnight."""
    where = [AuditLog.user_id == user_id, AuditLog.actor_kind == ActorKind.AGENT.value]
    if since is not None:
        where.append(AuditLog.created_at >= (since if since.tzinfo else since.replace(tzinfo=dt.UTC)))
    if entity_type:
        where.append(AuditLog.entity_type == entity_type)
    if entity_id:
        where.append(AuditLog.entity_id == entity_id)
    total = int((await db.execute(select(func.count(AuditLog.id)).where(*where))).scalar_one())
    rows = (
        await db.execute(
            select(AuditLog, AgentKey.name)
            .outerjoin(AgentKey, AuditLog.agent_key_id == AgentKey.id)
            .where(*where)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    items = [
        AuditEntry(
            id=row.id,
            at=row.created_at,
            action=row.action,
            entity_type=row.entity_type,
            entity_id=row.entity_id,
            agent_key_id=row.agent_key_id,
            agent_key_name=name,
            before=row.before,
            after=row.after,
        )
        for row, name in rows
    ]
    return Page.of(items, total, limit, offset)
