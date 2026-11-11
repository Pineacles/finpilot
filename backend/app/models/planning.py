import datetime as dt

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, String, false, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import BudgetPeriod, Frequency, in_list
from app.models.types import CURRENCY, MONEY, NOW, UUID, new_id, now_utc


class Budget(Base):
    __tablename__ = "budgets"
    __table_args__ = (
        CheckConstraint(in_list("period", BudgetPeriod), name="period"),
        Index("ix_budgets_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    category_id: Mapped[str | None] = mapped_column(
        UUID, ForeignKey("categories.id", ondelete="CASCADE"), nullable=True
    )  # null = overall budget
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    amount: Mapped[float] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(CURRENCY, nullable=False, default="CHF")
    period: Mapped[str] = mapped_column(String(8), nullable=False)  # weekly|monthly|yearly
    start_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    end_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )


class SavingsGoal(Base):
    __tablename__ = "savings_goals"
    __table_args__ = (Index("ix_savings_goals_user_id", "user_id"),)

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    target_amount: Mapped[float] = mapped_column(MONEY, nullable=False)
    current_amount: Mapped[float] = mapped_column(MONEY, nullable=False, default=0, server_default=text("0"))
    target_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(CURRENCY, nullable=False, default="CHF")
    linked_account_id: Mapped[str | None] = mapped_column(
        UUID, ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True
    )  # when set, progress = account balance
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )


class Milestone(Base):
    __tablename__ = "milestones"
    __table_args__ = (Index("ix_milestones_user_id", "user_id"),)

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    target_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    target_net_worth: Mapped[float | None] = mapped_column(MONEY, nullable=True)
    target_savings: Mapped[float | None] = mapped_column(MONEY, nullable=True)
    achieved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    achieved_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )


class RecurringExpense(Base):
    __tablename__ = "recurring_expenses"
    __table_args__ = (
        CheckConstraint(in_list("frequency", Frequency), name="frequency"),
        Index("ix_recurring_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    amount: Mapped[float] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(CURRENCY, nullable=False, default="CHF")
    frequency: Mapped[str] = mapped_column(String(10), nullable=False)  # weekly|monthly|quarterly|yearly
    next_due_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    category_id: Mapped[str | None] = mapped_column(
        UUID, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True
    )
    account_id: Mapped[str | None] = mapped_column(
        UUID, ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True
    )
    merchant_id: Mapped[str | None] = mapped_column(
        UUID, ForeignKey("merchants.id", ondelete="SET NULL"), nullable=True
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )
