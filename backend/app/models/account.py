import datetime as dt
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import CHAR, JSONB
from sqlalchemy.engine.default import DefaultExecutionContext
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import AccountKind, ObservationSource, OpeningBalanceSource, in_list
from app.models.types import CURRENCY, MONEY, NOW, UUID, default_currency, new_id, now_utc, owned_fk

if TYPE_CHECKING:
    from app.models.user import User


def _default_opening_source(context: DefaultExecutionContext) -> str | None:
    """An account created with an opening balance and no stated source was set by a person."""
    params = context.get_current_parameters()
    return "manual" if params.get("opening_balance") is not None else None


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_accounts_id_user_id"),
        owned_fk("settlement_account_id", "accounts", ondelete="SET NULL"),
        CheckConstraint(in_list("kind", AccountKind), name="kind"),
        CheckConstraint("settlement_account_id IS NULL OR kind = 'card'", name="settlement_card_only"),
        CheckConstraint(
            in_list("opening_balance_source", OpeningBalanceSource, nullable=True),
            name="opening_balance_source",
        ),
        Index("ix_accounts_user_id", "user_id"),
        Index("uq_accounts_user_name", "user_id", "name", unique=True),
        Index(
            "uq_accounts_user_iban",
            "user_id",
            "iban",
            unique=True,
            postgresql_where=text("iban IS NOT NULL"),
        ),
        Index(
            "uq_accounts_user_card",
            "user_id",
            "card_last4",
            unique=True,
            postgresql_where=text("card_last4 IS NOT NULL"),
        ),
        Index("ix_accounts_settlement_account_id", "settlement_account_id"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)  # bank|card|broker|cash
    currency: Mapped[str] = mapped_column(CURRENCY, nullable=False, default=default_currency)
    institution: Mapped[str | None] = mapped_column(String(32), nullable=True)
    iban: Mapped[str | None] = mapped_column(String(34), nullable=True)
    card_last4: Mapped[str | None] = mapped_column(CHAR(4), nullable=True)
    external_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    settlement_account_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    # card only: {"patterns": [...], "counterparty_ibans": [...]}; empty means connector defaults
    settlement_match: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    opening_balance: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    opening_balance_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    # manual: a person set the anchor (never overwritten); derived: implied by a statement. NULL with
    # an opening balance counts as manual.
    opening_balance_source: Mapped[str | None] = mapped_column(
        String(8), nullable=True, default=_default_opening_source
    )
    reconciled_through: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    archived_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )

    user: Mapped["User"] = relationship(back_populates="accounts")

    @property
    def settlement_patterns(self) -> list[str] | None:
        """Issuer-match keywords from `settlement_match["patterns"]` (None when unset)."""
        patterns = (self.settlement_match or {}).get("patterns")
        return list(patterns) if patterns else None

    @property
    def counterparty_ibans(self) -> list[str] | None:
        """Bill debit IBANs from `settlement_match["counterparty_ibans"]` (None when unset)."""
        ibans = (self.settlement_match or {}).get("counterparty_ibans")
        return list(ibans) if ibans else None


class BalanceObservation(Base):
    """A balance reported by a source. Used as a check, never as the ledger."""

    __tablename__ = "balance_observations"
    __table_args__ = (
        owned_fk("account_id", "accounts", ondelete="CASCADE"),
        owned_fk("import_batch_id", "import_batches", ondelete="SET NULL"),
        owned_fk("notification_id", "notifications", ondelete="SET NULL"),
        CheckConstraint(in_list("source", ObservationSource), name="source"),
        Index("ix_balance_obs_account_observed", "account_id", text("observed_at DESC")),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    account_id: Mapped[str] = mapped_column(UUID, nullable=False)
    observed_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    balance: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    import_batch_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    notification_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    ledger_balance: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    difference: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
