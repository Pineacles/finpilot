import datetime as dt

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.types import NOW, UUID, new_id, now_utc


class WatchlistItem(Base):
    """A symbol the user wants to keep an eye on: live price + day change
    only, no AI analysis or recommendations. Separate from StockPosition:
    watching a ticker does not imply holding it."""

    __tablename__ = "watchlist_items"
    __table_args__ = (
        Index("uq_watchlist_user_symbol", "user_id", "symbol", unique=True),
        Index("ix_watchlist_items_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    added_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )
