"""Swiss QR-bills the owner scanned or pasted: a reminder to pay, with the payment details."""

import datetime as dt
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import QrBillStatus, in_list
from app.models.types import CURRENCY, MONEY, NOW, UUID, new_id, now_utc


class QrBill(Base):
    __tablename__ = "qr_bills"
    __table_args__ = (
        UniqueConstraint("user_id", "payload_hash", name="uq_qr_bills_user_payload"),
        CheckConstraint(in_list("status", QrBillStatus), name="status"),
        CheckConstraint("reference_type IN ('QRR', 'SCOR', 'NON')", name="reference_type"),
        CheckConstraint("amount IS NULL OR amount >= 0", name="amount"),
        Index("ix_qr_bills_user_status_due", "user_id", "status", "due_date"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    creditor_name: Mapped[str] = mapped_column(String(70), nullable=False)
    creditor_address: Mapped[str | None] = mapped_column(String(200), nullable=True)
    iban: Mapped[str] = mapped_column(String(21), nullable=False)
    amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)  # null: the payer enters it
    currency: Mapped[str] = mapped_column(CURRENCY, nullable=False)
    reference_type: Mapped[str] = mapped_column(String(4), nullable=False)
    reference: Mapped[str | None] = mapped_column(String(27), nullable=True)
    message: Mapped[str | None] = mapped_column(String(140), nullable=True)
    due_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(8), nullable=False, default="open", server_default="open")
    paid_on: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )
