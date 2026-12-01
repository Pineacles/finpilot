import datetime as dt
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, SmallInteger, String, text
from sqlalchemy.dialects.postgresql import CHAR
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import SnapshotWriter, TradeType, in_list
from app.models.types import (
    CURRENCY,
    MONEY,
    NOW,
    PERCENT,
    PRICE,
    QTY,
    UUID,
    default_currency,
    new_id,
    now_utc,
    owned_fk,
)


class StockPosition(Base):
    """A holding in a broker account.

    Cash stays a position with `symbol = 'CASH'` and `asset_type = 'cash'` per
    account and currency. Prices live in `quotes`; P&L is computed.
    """

    __tablename__ = "stock_positions"
    __table_args__ = (
        owned_fk("account_id", "accounts", ondelete="CASCADE"),
        Index("uq_positions_account_symbol_ccy", "account_id", "symbol", "currency", unique=True),
        Index("ix_positions_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    account_id: Mapped[str] = mapped_column(UUID, nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    isin: Mapped[str | None] = mapped_column(CHAR(12), nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    asset_type: Mapped[str | None] = mapped_column(String(12), nullable=True)
    quantity: Mapped[Decimal] = mapped_column(QTY, nullable=False)
    avg_cost_price: Mapped[Decimal] = mapped_column(PRICE, nullable=False)
    currency: Mapped[str] = mapped_column(CURRENCY, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="manual", server_default="manual")
    external_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc, server_default=NOW
    )


class StockTransaction(Base):
    __tablename__ = "stock_transactions"
    __table_args__ = (
        owned_fk("account_id", "accounts", ondelete="CASCADE"),
        owned_fk("import_batch_id", "import_batches", ondelete="SET NULL"),
        CheckConstraint(in_list("type", TradeType), name="type"),
        Index("ix_trades_account_executed", "account_id", "executed_at"),
        Index("ix_trades_import_batch", "import_batch_id"),
        Index(
            "uq_trades_external_ref",
            "user_id",
            "account_id",
            "source",
            "external_ref",
            unique=True,
            postgresql_where=text("external_ref IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    account_id: Mapped[str] = mapped_column(UUID, nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    # buy|sell|dividend|fee|deposit|withdrawal|interest
    type: Mapped[str] = mapped_column(String(10), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(QTY, nullable=False)
    price: Mapped[Decimal] = mapped_column(PRICE, nullable=False)
    fees: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0, server_default=text("0"))
    currency: Mapped[str] = mapped_column(CURRENCY, nullable=False)
    executed_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="manual", server_default="manual")
    external_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Signed effect on the account's CASH position, in the base currency; null = no cash movement
    # (a trade booked with deduct_from_cash off). The cash balance is the sum of this column.
    cash_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    import_batch_id: Mapped[str | None] = mapped_column(UUID, nullable=True)


class PortfolioSnapshot(Base):
    __tablename__ = "portfolio_snapshots"
    __table_args__ = (
        owned_fk("account_id", "accounts", ondelete="CASCADE"),
        CheckConstraint(in_list("written_by", SnapshotWriter), name="written_by"),
        Index(
            "uq_snapshots",
            "user_id",
            "account_id",
            "snapshot_date",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    account_id: Mapped[str | None] = mapped_column(UUID, nullable=True)  # null = all accounts
    snapshot_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    total_value: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    total_cost: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    total_pnl: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(CURRENCY, nullable=False, default=default_currency)
    written_by: Mapped[str] = mapped_column(String(8), nullable=False, default="job")


class SymbolClassification(Base):
    """Per-user asset-type classification for a symbol.

    Used to cleanly separate individual-stock performance from index/ETF holdings
    when benchmarking against S&P 500. If no row exists for a (user, symbol),
    it defaults to 'equity' (classifier tries to upsert on first sighting).
    """

    __tablename__ = "symbol_classifications"
    __table_args__ = (Index("uq_symbol_class_user_symbol", "user_id", "symbol", unique=True),)

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    asset_type: Mapped[str] = mapped_column(
        String(20), nullable=False
    )  # equity|etf|index|crypto|bond|commodity|cash
    source: Mapped[str] = mapped_column(String(10), nullable=False)  # auto|user|agent
    # What the broker calls the instrument (etf, stock, bond, fund, cfd, ...). Display only: unlike
    # asset_type ("private" stops the quote job) nothing is decided by it.
    instrument_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc, server_default=NOW
    )


class Quote(Base):
    """Latest market price per symbol. Market data, not user-owned."""

    __tablename__ = "quotes"

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    price: Mapped[Decimal] = mapped_column(PRICE, nullable=False)
    currency: Mapped[str] = mapped_column(CURRENCY, nullable=False)
    change: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    change_pct: Mapped[Decimal | None] = mapped_column(PERCENT, nullable=True)
    as_of: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fetched_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DailyClose(Base):
    """The close of one symbol on one day, in the symbol's major currency. Market data, not user-owned.

    `source`: `quote` is the day's last stored quote (the quotes job overwrites it all day, so the
    final write is the close), `feed` a daily close backfilled from the price feed, `demo` synthetic.
    """

    __tablename__ = "daily_closes"
    __table_args__ = (CheckConstraint("source IN ('quote', 'feed', 'demo')", name="source"),)

    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    close_date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    close: Mapped[Decimal] = mapped_column(PRICE, nullable=False)
    currency: Mapped[str] = mapped_column(CURRENCY, nullable=False)
    source: Mapped[str] = mapped_column(String(8), nullable=False)


class HoldingColor(Base):
    """The data hue (0 to 5) of a holding, per user and symbol.

    Kept apart from `stock_positions` because a fully sold position row is deleted and the colour
    must survive that (and a later re-buy).
    """

    __tablename__ = "holding_colors"
    __table_args__ = (CheckConstraint("color_index BETWEEN 0 AND 5", name="color_index"),)

    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    color_index: Mapped[int] = mapped_column(SmallInteger, nullable=False)
