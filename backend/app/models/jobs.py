import datetime as dt

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import JobStatus, in_list
from app.models.types import UUID


class JobRun(Base):
    """One run of a background job (replaces sync_logs). `user_id` is null for global jobs."""

    __tablename__ = "job_runs"
    __table_args__ = (
        CheckConstraint(in_list("status", JobStatus), name="status"),
        Index("ix_job_runs_job_started", "job", text("started_at DESC")),
        Index("ix_job_runs_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[str | None] = mapped_column(
        UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    job: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(8), nullable=False)
    items: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
