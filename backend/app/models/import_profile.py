import datetime as dt
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.types import NOW, UUID, new_id, now_utc, owned_fk


class ImportProfile(Base):
    """A saved, reusable column mapping for the generic CSV importer.

    Lets a user teach FinPilot an unknown CSV export once (date/amount/
    description columns, date format, decimal separator, ...) and reuse it
    for future imports without any code change. See connectors/generic_csv.py
    and POST /api/import/csv/{preview,mapped}.
    """

    __tablename__ = "import_profiles"
    __table_args__ = (
        owned_fk("account_id", "accounts", ondelete="CASCADE"),
        Index("uq_import_profiles_user_name", "user_id", "name", unique=True),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    account_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    mapping: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )
