"""Agent API keys: creation, listing, revocation and lookup by sha256 of the full key."""

import datetime as dt

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tokens import agent_key_prefix, new_agent_key, scope_from_key_format, sha256_hex
from app.models.agent_key import AgentKey
from app.models.enums import ActorKind, AgentScope
from app.services import audit
from app.services.actor import Actor

LAST_USED_WRITE_INTERVAL = dt.timedelta(minutes=1)
# Keys created through the web UI expire after this many days unless the owner picks another number.
DEFAULT_EXPIRY_DAYS = 90


class AgentKeyError(ValueError):
    """Invalid key parameters."""


async def create_key(
    db: AsyncSession,
    actor: Actor,
    *,
    name: str,
    scope: AgentScope,
    ingest_source: str | None,
    expires_days: int | None,
    now: dt.datetime,
) -> tuple[str, AgentKey]:
    """Create a key. Returns (plain key, row); the plain key is never stored."""
    if (scope == AgentScope.INGEST) != (ingest_source is not None):
        raise AgentKeyError("ingest_source is required for ingest keys and only allowed for them")
    key = new_agent_key(scope)
    row = AgentKey(
        user_id=actor.user_id,
        name=name,
        prefix=agent_key_prefix(key),
        key_hash=sha256_hex(key),
        scope=scope.value,
        ingest_source=ingest_source,
        expires_at=now + dt.timedelta(days=expires_days) if expires_days else None,
    )
    db.add(row)
    await db.flush()
    await audit.record_for_actor(
        db,
        actor,
        "agent_key.create",
        entity_type="agent_key",
        entity_id=row.id,
        after={"name": name, "scope": scope.value, "ingest_source": ingest_source, "prefix": row.prefix},
    )
    return key, row


async def list_keys(db: AsyncSession, user_id: str) -> list[AgentKey]:
    result = await db.execute(
        select(AgentKey).where(AgentKey.user_id == user_id).order_by(AgentKey.created_at.desc())
    )
    return list(result.scalars())


async def revoke_key(db: AsyncSession, actor: Actor, key_id: str, now: dt.datetime) -> bool:
    row = (
        await db.execute(select(AgentKey).where(AgentKey.id == key_id, AgentKey.user_id == actor.user_id))
    ).scalar_one_or_none()
    if row is None:
        return False
    if row.revoked_at is None:
        row.revoked_at = now
        await audit.record_for_actor(
            db,
            actor,
            "agent_key.revoke",
            entity_type="agent_key",
            entity_id=row.id,
            after={"prefix": row.prefix},
        )
        await db.flush()
    return True


async def revoke_all_keys(db: AsyncSession, actor: Actor, now: dt.datetime) -> int:
    """Revoke every active key of the actor's user. Returns how many were revoked."""
    result = await db.execute(
        update(AgentKey)
        .where(AgentKey.user_id == actor.user_id, AgentKey.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    count = int(result.rowcount or 0)
    await audit.record_for_actor(
        db, actor, "agent_key.revoke_all", entity_type="agent_key", after={"revoked": count}
    )
    return count


async def authenticate_key(
    db: AsyncSession, raw_key: str | None, now: dt.datetime, ip: str | None
) -> AgentKey | None:
    """The key row when `raw_key` is known, not revoked and not expired. Updates
    `last_used_*` at most once a minute."""
    if not raw_key or scope_from_key_format(raw_key) is None:
        return None
    row = (
        await db.execute(select(AgentKey).where(AgentKey.key_hash == sha256_hex(raw_key)))
    ).scalar_one_or_none()
    if row is None or row.revoked_at is not None:
        return None
    if row.expires_at is not None and row.expires_at <= now:
        return None
    if row.last_used_at is None or now - row.last_used_at >= LAST_USED_WRITE_INTERVAL:
        row.last_used_at = now
        row.last_used_ip = ip
        await db.commit()  # the throttled bookkeeping write must survive a read-only request
    return row


def actor_for_key(row: AgentKey) -> Actor:
    kind = ActorKind.INGEST if row.scope == AgentScope.INGEST else ActorKind.AGENT
    return Actor(kind=kind, user_id=row.user_id, agent_key_id=row.id)
