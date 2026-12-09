import datetime as dt
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    event,
    false,
    inspect,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import CHAR, JSONB
from sqlalchemy.engine.default import DefaultExecutionContext
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.database import Base
from app.models.enums import (
    BatchStatus,
    CardStatementStatus,
    CategorySource,
    NotesSource,
    NotificationStatus,
    Reconciliation,
    TransactionKind,
    TransactionStatus,
    in_list,
)
from app.models.types import (
    CONFIDENCE,
    CURRENCY,
    MONEY,
    NOW,
    RATE,
    UUID,
    default_currency,
    new_id,
    now_utc,
    owned_fk,
)


def _default_booking_date(context: DefaultExecutionContext) -> dt.date | None:
    """Booked rows built by code that predates `booking_date` get their event date."""
    params = context.get_current_parameters()
    return params.get("date") if params.get("status") == "booked" else None


# A pending row that nobody gave an expiry still ends: the longest connector time to live (the card
# policy). Connectors and the live ingest set their own; this is the guarantee behind them.
DEFAULT_PENDING_TTL_DAYS = 40
# The one exemption: a derived row (the card-side stand-in for a bill payment) is pending on purpose
# and has NO expiry (NULL); the real payment replaces it. Statement authority and the expiry job skip it.
NEVER_EXPIRES_SOURCE = "derived"


def _default_pending_expiry(context: DefaultExecutionContext) -> dt.datetime | None:
    """Pending rows built without `pending_expires_at` get one, so the daily expiry job sees them."""
    params = context.get_current_parameters()
    if params.get("status") != "pending" or params.get("source") == NEVER_EXPIRES_SOURCE:
        return None
    return now_utc() + dt.timedelta(days=DEFAULT_PENDING_TTL_DAYS)


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_transactions_id_user_id"),
        owned_fk("account_id", "accounts", ondelete="CASCADE"),
        owned_fk("merchant_id", "merchants", ondelete="SET NULL"),
        owned_fk("category_id", "categories", ondelete="SET NULL"),
        owned_fk("import_batch_id", "import_batches", ondelete="SET NULL"),
        owned_fk("card_statement_id", "card_statements", ondelete="SET NULL", use_alter=True),
        owned_fk("transfer_peer_id", "transactions", ondelete="SET NULL"),
        owned_fk("trip_id", "trips", ondelete="SET NULL"),
        CheckConstraint(in_list("status", TransactionStatus), name="status"),
        CheckConstraint(in_list("kind", TransactionKind), name="kind"),
        CheckConstraint(
            in_list("category_source", CategorySource, nullable=True),
            name="category_source",
        ),
        CheckConstraint("status <> 'booked' OR booking_date IS NOT NULL", name="booked_has_booking_date"),
        CheckConstraint(
            "status <> 'pending' OR pending_expires_at IS NOT NULL OR source = 'derived'",
            name="pending_has_expiry",
        ),
        CheckConstraint(in_list("notes_source", NotesSource, nullable=True), name="notes_source"),
        CheckConstraint(
            "original_currency IS NULL OR original_amount IS NOT NULL", name="original_currency_amount"
        ),
        Index("ix_txn_user_date", "user_id", text("date DESC")),
        Index("ix_txn_user_category_date", "user_id", "category_id", text("date DESC"), text("id DESC")),
        Index("ix_txn_account_date", "account_id", "date"),
        Index(
            "ix_txn_pending_match",
            "account_id",
            "amount",
            postgresql_where=text("status = 'pending'"),
        ),
        Index(
            "uq_txn_external_ref",
            "user_id",
            "account_id",
            "source",
            "external_ref",
            unique=True,
            postgresql_where=text("external_ref IS NOT NULL"),
        ),
        Index(
            "uq_txn_dedup_key",
            "user_id",
            "account_id",
            "source",
            "dedup_key",
            unique=True,
            postgresql_where=text("dedup_key IS NOT NULL"),
        ),
        Index("ix_txn_category_id", "category_id"),
        Index("ix_txn_trip_id", "trip_id"),
        Index("ix_txn_merchant_id", "merchant_id"),
        Index("ix_txn_import_batch_id", "import_batch_id"),
        Index("ix_txn_card_statement_id", "card_statement_id"),
        Index("ix_txn_review", "user_id", postgresql_where=text("needs_review")),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    account_id: Mapped[str] = mapped_column(UUID, nullable=False)
    status: Mapped[str] = mapped_column(String(8), nullable=False, default="booked")
    kind: Mapped[str] = mapped_column(String(12), nullable=False, default="regular", server_default="regular")
    date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    booking_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True, default=_default_booking_date)
    value_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(CURRENCY, nullable=False, default=default_currency)
    original_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    original_currency: Mapped[str | None] = mapped_column(CURRENCY, nullable=True)
    fx_rate: Mapped[Decimal | None] = mapped_column(RATE, nullable=True)
    # `amount` is an estimate (a live notification in a foreign currency, converted with a stored
    # rate plus the issuer markup) until a statement line replaces it with the booked amount.
    amount_estimated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    merchant_raw: Mapped[str | None] = mapped_column(String(255), nullable=True)
    merchant: Mapped[str] = mapped_column(String(255), nullable=False)
    merchant_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    counterparty_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    counterparty_iban: Mapped[str | None] = mapped_column(String(34), nullable=True)
    card_last4: Mapped[str | None] = mapped_column(CHAR(4), nullable=True)
    category_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    category_source: Mapped[str | None] = mapped_column(String(12), nullable=True)
    # A confirmed trip owns the row; the category and source it had before are kept to restore them.
    trip_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    trip_prev_category_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    trip_prev_category_source: Mapped[str | None] = mapped_column(String(12), nullable=True)
    category_confidence: Mapped[Decimal | None] = mapped_column(CONFIDENCE, nullable=True)
    notes: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # Who wrote `notes` (user | agent | system). Only a person's notes make a row "edited".
    notes_source: Mapped[str | None] = mapped_column(String(8), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    external_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    dedup_key: Mapped[str | None] = mapped_column(CHAR(64), nullable=True)
    import_batch_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    card_statement_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    transfer_peer_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    match_confidence: Mapped[Decimal | None] = mapped_column(CONFIDENCE, nullable=True)
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    review_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pending_expires_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=_default_pending_expiry
    )
    void_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # References of other sources for the same real payment: {source: external_ref}.
    source_refs: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    # What each upgrade of this row from a statement replaced and why (newest last), for review.
    merge_log: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc, server_default=NOW
    )


@event.listens_for(Transaction, "before_update")
def _pending_keeps_an_expiry(_mapper: object, _connection: object, target: Transaction) -> None:
    """A row that BECOMES pending (restored, reverted) gets an expiry too: no pending row can live
    forever. The CHECK constraint is the backstop for writes that bypass the ORM."""
    if (
        target.status == "pending"
        and target.pending_expires_at is None
        and target.source != NEVER_EXPIRES_SOURCE
    ):
        target.pending_expires_at = now_utc() + dt.timedelta(days=DEFAULT_PENDING_TTL_DAYS)


class TransactionSplit(Base):
    """One allocation of a split transaction: a category, a part of the amount and a note.

    `amount` has the sign of the parent transaction, and the allocations of one transaction add up to
    its amount exactly (the split service enforces it). Statistics, budgets and the category views use
    the allocations in place of the parent's own category; a transaction without allocations is not split.
    """

    __tablename__ = "transaction_splits"
    __table_args__ = (
        owned_fk("transaction_id", "transactions", ondelete="CASCADE"),
        owned_fk("category_id", "categories", ondelete="NO ACTION"),
        CheckConstraint("amount <> 0", name="amount_nonzero"),
        Index("ix_splits_transaction_id", "transaction_id"),
        Index("ix_splits_category_id", "category_id"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    transaction_id: Mapped[str] = mapped_column(UUID, nullable=False)
    category_id: Mapped[str] = mapped_column(UUID, nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0, server_default=text("0"))


class ImportBatch(Base):
    """One row per statement inside an uploaded file."""

    __tablename__ = "import_batches"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_import_batches_id_user_id"),
        owned_fk("account_id", "accounts", ondelete="CASCADE"),
        CheckConstraint(in_list("status", BatchStatus), name="status"),
        CheckConstraint(in_list("reconciliation", Reconciliation), name="reconciliation"),
        Index("uq_import_batches_file", "user_id", "file_sha256", "part_index", unique=True),
        Index("ix_import_batches_account_period", "account_id", text("period_end DESC")),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    account_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    connector: Mapped[str] = mapped_column(String(32), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    part_index: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0, server_default=text("0"))
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    statement_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sequence_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    period_start: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    opening_balance: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    closing_balance: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    rows_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    rows_inserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    rows_merged: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    rows_duplicate: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    rows_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    reconciliation: Mapped[str] = mapped_column(
        String(16), nullable=False, default="not_applicable", server_default="not_applicable"
    )
    reconciliation_diff: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    # A difference the user accepted (review action): counted into the ledger check of this and every
    # later statement, never written to the ledger rows.
    adjustment_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    adjustment_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    adjusted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    report: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )
    committed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Notification(Base):
    """Inbox of live events (mail or phone push); raw source of pending rows."""

    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_notifications_id_user_id"),
        owned_fk("account_id", "accounts", ondelete="CASCADE"),
        owned_fk("transaction_id", "transactions", ondelete="SET NULL"),
        CheckConstraint(in_list("status", NotificationStatus), name="status"),
        Index("uq_notifications_source_id", "user_id", "source", "external_id", unique=True),
        Index("ix_notifications_user_status", "user_id", "status"),
        Index("ix_notifications_transaction_id", "transaction_id"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    account_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    event_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    currency: Mapped[str | None] = mapped_column(CURRENCY, nullable=True)
    merchant_raw: Mapped[str | None] = mapped_column(String(255), nullable=True)
    card_last4: Mapped[str | None] = mapped_column(CHAR(4), nullable=True)
    account_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    balance_after: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    # Why a notification waits in the review queue when the status alone does not say ("no exchange rate").
    status_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    transaction_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    parser_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    raw_text_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )


class CardStatement(Base):
    """One row per card bill."""

    __tablename__ = "card_statements"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_card_statements_id_user_id"),
        owned_fk("card_account_id", "accounts", ondelete="CASCADE"),
        owned_fk("bank_transaction_id", "transactions", ondelete="SET NULL"),
        owned_fk(
            "card_payment_transaction_id",
            "transactions",
            ondelete="SET NULL",
            name="fk_card_statements_card_payment_txn_id_user_id_transactions",
        ),
        CheckConstraint(in_list("status", CardStatementStatus), name="status"),
        Index("ix_card_statements_card_date", "card_account_id", text("bill_date DESC")),
        Index(
            "uq_card_statements_bank_txn",
            "bank_transaction_id",
            unique=True,
            postgresql_where=text("bank_transaction_id IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    card_account_id: Mapped[str] = mapped_column(UUID, nullable=False)
    bank_transaction_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    card_payment_transaction_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    bill_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    amount_due: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    items_total: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    covered_from: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    covered_to: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    difference: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc, server_default=NOW
    )


class MailCursor(Base):
    __tablename__ = "mail_cursors"
    __table_args__ = (Index("uq_mail_cursors_user_mailbox", "user_id", "mailbox", unique=True),)

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    mailbox: Mapped[str] = mapped_column(String(128), nullable=False)
    uidvalidity: Mapped[int] = mapped_column(BigInteger, nullable=False)
    last_uid: Mapped[int] = mapped_column(BigInteger, nullable=False)
    last_success_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(
        String(500), nullable=True
    )  # fixed error class, never server text
    # Backoff state of the connection (P2-08): consecutive failures, when the current streak began
    # and the earliest next attempt. `uidvalidity = 0` means no folder has been read yet.
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    failing_since: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_attempt_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


SPLIT_RESCALED = "split_rescaled"


def _rescale_parts(parts: list[TransactionSplit], new_amount: Decimal) -> None:
    """Scale the parts to `new_amount` in proportion; the cent remainder goes to the largest part."""
    base = sum((abs(p.amount) for p in parts), Decimal(0))
    target = abs(new_amount)
    sign = Decimal(-1) if new_amount < 0 else Decimal(1)
    cent = Decimal("0.01")
    shares = [(abs(p.amount) * target / base).quantize(cent, rounding=ROUND_HALF_UP) for p in parts]
    largest = max(range(len(parts)), key=lambda i: shares[i])
    shares[largest] += target - sum(shares, Decimal(0))
    for part, share in zip(parts, shares, strict=True):
        part.amount = sign * share


def _keep_splits_equal(session: Session, flush_context: object, instances: object) -> None:
    """A booked amount that differs from the pending one (a statement merge, a swap, an undo) would
    leave the parts of a split not adding up. Scale them proportionally and ask for a review."""
    for obj in list(session.dirty):
        if not isinstance(obj, Transaction):
            continue
        history = inspect(obj).attrs.amount.history
        if not history.has_changes() or not history.deleted or history.deleted[0] == obj.amount:
            continue
        parts = list(
            session.execute(
                select(TransactionSplit)
                .where(TransactionSplit.transaction_id == obj.id)
                .order_by(TransactionSplit.position, TransactionSplit.id)
            )
            .scalars()
            .all()
        )
        base = sum((abs(p.amount) for p in parts), Decimal(0))
        if not parts or not base or obj.amount == 0:
            continue
        if sum((p.amount for p in parts), Decimal(0)) == obj.amount:
            continue
        _rescale_parts(parts, obj.amount)
        obj.needs_review = True
        obj.review_reason = SPLIT_RESCALED


event.listen(Session, "before_flush", _keep_splits_equal)
