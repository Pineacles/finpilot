"""Audit rows for security events and for writes by agents, ingest keys and the CLI."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.models.audit import AuditLog
from app.models.enums import ActorKind
from app.services.actor import Actor

EMAIL_MAX = 320


async def record(
    db: AsyncSession,
    *,
    action: str,
    actor_kind: ActorKind,
    user_id: str | None = None,
    actor_email: str | None = None,
    agent_key_id: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> AuditLog:
    """Add one audit row to the session (flushed, not committed: the caller commits)."""
    row = AuditLog(
        user_id=user_id,
        actor_email=actor_email[:EMAIL_MAX] if actor_email else None,
        actor_kind=actor_kind.value,
        agent_key_id=agent_key_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before=before,
        after=after,
        request_id=request_id,
        created_at=clock.utcnow(),
    )
    db.add(row)
    await db.flush()
    return row


async def record_for_actor(db: AsyncSession, actor: Actor, action: str, **fields: Any) -> AuditLog:
    return await record(
        db,
        action=action,
        actor_kind=actor.kind,
        user_id=actor.user_id,
        agent_key_id=actor.agent_key_id,
        **fields,
    )
