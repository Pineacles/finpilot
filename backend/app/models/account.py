import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Float, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False)  # brokerage|credit_card|bank
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="CHF")
    balance: Mapped[float | None] = mapped_column(
        Float, nullable=True, default=None
    )  # User-set balance anchor
    balance_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )  # Date the balance was set
    # credit_card only: issuer-match keywords (lowercase) used by services/settlement.py
    # to detect the bank-side settlement payment for this card. Empty/None ->
    # services/settlement.DEFAULT_SETTLEMENT_PATTERNS is used instead.
    settlement_patterns: Mapped[list[str] | None] = mapped_column(JSON, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))

    user: Mapped["User"] = relationship(back_populates="accounts")
