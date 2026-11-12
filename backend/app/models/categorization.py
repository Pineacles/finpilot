import datetime as dt
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    false,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import CHAR
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import CategoryType, MatchField, MatchType, RuleAuthor, TransactionKind, in_list
from app.models.types import MONEY, NOW, UUID, new_id, now_utc, owned_fk


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_categories_id_user_id"),
        owned_fk("parent_id", "categories", ondelete="SET NULL"),
        CheckConstraint(in_list("type", CategoryType), name="type"),
        CheckConstraint("color_index IS NULL OR color_index BETWEEN 0 AND 5", name="color_index"),
        Index(
            "uq_categories_user_parent_name",
            "user_id",
            "parent_id",
            "name",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_categories_parent_id", "parent_id"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    type: Mapped[str] = mapped_column(String(10), nullable=False)  # income|expense|transfer
    parent_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    icon: Mapped[str | None] = mapped_column(String(50), nullable=True)
    color: Mapped[str | None] = mapped_column(CHAR(7), nullable=True)  # hex
    # One of the six data hues of the design (0 to 5); set on create to the least used index.
    color_index: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))


class Merchant(Base):
    """Known merchant with a default category. Per-user. Matching lives in categorization_rules."""

    __tablename__ = "merchants"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_merchants_id_user_id"),
        owned_fk("default_category_id", "categories", ondelete="SET NULL"),
        Index("uq_merchants_user_name", "user_id", "name", unique=True),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    default_category_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )


class CategorizationRule(Base):
    __tablename__ = "categorization_rules"
    __table_args__ = (
        owned_fk("merchant_id", "merchants", ondelete="CASCADE"),
        owned_fk("category_id", "categories", ondelete="SET NULL"),
        owned_fk("account_id", "accounts", ondelete="CASCADE"),
        CheckConstraint(in_list("match_field", MatchField), name="match_field"),
        CheckConstraint(in_list("match_type", MatchType), name="match_type"),
        CheckConstraint(in_list("created_by", RuleAuthor), name="created_by"),
        CheckConstraint(in_list("set_kind", TransactionKind, nullable=True), name="set_kind"),
        Index("ix_rules_user_priority", "user_id", "priority"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    merchant_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    category_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    set_kind: Mapped[str | None] = mapped_column(String(12), nullable=True)
    match_field: Mapped[str] = mapped_column(String(20), nullable=False)
    match_type: Mapped[str] = mapped_column(String(8), nullable=False)
    pattern: Mapped[str] = mapped_column(String(255), nullable=False)
    account_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    amount_min: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    amount_max: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100, server_default=text("100"))
    created_by: Mapped[str] = mapped_column(String(8), nullable=False)
    hit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    last_hit_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # A rule that timed out is switched off and says why (a regular expression that is too slow).
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    disabled_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )
