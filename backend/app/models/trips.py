"""Trips (a confirmed stretch of foreign payments) and the names the owner has checked."""

import datetime as dt

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.types import NOW, UUID, new_id, now_utc


class Trip(Base):
    """A trip the owner confirmed. Its transactions leave the everyday figures unless `count_in_averages`."""

    __tablename__ = "trips"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_trips_id_user_id"),
        CheckConstraint("end_date >= start_date", name="dates"),
        Index("ix_trips_user_start", "user_id", "start_date"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    start_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    end_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    count_in_averages: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )


class NameCheck(Base):
    """The owner looked at this name (the normalised bank text) in the names check and it is right."""

    __tablename__ = "name_checks"

    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    checked_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )
