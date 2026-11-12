import datetime as dt
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import CHAR, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import AgentScope, in_list
from app.models.types import NOW, UUID, new_id, now_utc


class AgentKey(Base):
    """API key for an assistant or the phone forwarder. Only the sha256 hex of the key is stored."""

    __tablename__ = "agent_keys"
    __table_args__ = (
        CheckConstraint(in_list("scope", AgentScope), name="scope"),
        CheckConstraint("(scope = 'ingest') = (ingest_source IS NOT NULL)", name="ingest_source"),
        Index("uq_agent_keys_key_hash", "key_hash", unique=True),
        Index("ix_agent_keys_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    scope: Mapped[str] = mapped_column(String(8), nullable=False)
    ingest_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )


class AgentIdempotency(Base):
    """What an agent write answered for an `Idempotency-Key`, kept for 24 hours.

    Only sha256 hashes are stored: of the key the caller chose and of the request (method, path and
    canonical body). The same key with the same request returns `response` again; the same key
    with another request is refused. The row is written in the same transaction as the change.
    """

    __tablename__ = "agent_idempotency"
    __table_args__ = (
        Index("uq_agent_idempotency_key", "agent_key_id", "key_hash", unique=True),
        Index("ix_agent_idempotency_created", "created_at"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    agent_key_id: Mapped[str] = mapped_column(
        UUID, ForeignKey("agent_keys.id", ondelete="CASCADE"), nullable=False
    )
    key_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    request_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    response: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )
