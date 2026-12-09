import datetime as dt
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import BudgetPeriod, Frequency, SubscriptionStatus, in_list
from app.models.types import CURRENCY, MONEY, NOW, UUID, default_currency, new_id, now_utc, owned_fk


class Budget(Base):
    __tablename__ = "budgets"
    __table_args__ = (
        owned_fk("category_id", "categories", ondelete="CASCADE"),
        CheckConstraint(in_list("period", BudgetPeriod), name="period"),
        Index("ix_budgets_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    category_id: Mapped[str | None] = mapped_column(UUID, nullable=True)  # null = overall budget
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(CURRENCY, nullable=False, default=default_currency)
    period: Mapped[str] = mapped_column(String(8), nullable=False)  # weekly|monthly|yearly
    start_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    end_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )


class SavingsGoal(Base):
    __tablename__ = "savings_goals"
    __table_args__ = (
        owned_fk("linked_account_id", "accounts", ondelete="SET NULL"),
        Index("ix_savings_goals_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    target_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    current_amount: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=0, server_default=text("0")
    )
    target_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(CURRENCY, nullable=False, default=default_currency)
    linked_account_id: Mapped[str | None] = mapped_column(
        UUID, nullable=True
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
    target_net_worth: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    target_savings: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    achieved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    achieved_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )


class RecurringExpense(Base):
    __tablename__ = "recurring_expenses"
    __table_args__ = (
        owned_fk("category_id", "categories", ondelete="SET NULL"),
        owned_fk("account_id", "accounts", ondelete="SET NULL"),
        owned_fk("merchant_id", "merchants", ondelete="SET NULL"),
        CheckConstraint(in_list("frequency", Frequency), name="frequency"),
        Index("ix_recurring_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(CURRENCY, nullable=False, default=default_currency)
    frequency: Mapped[str] = mapped_column(String(10), nullable=False)  # weekly|monthly|quarterly|yearly
    next_due_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    category_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    account_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    merchant_id: Mapped[str | None] = mapped_column(UUID, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )


class LoanScenario(Base):
    """A saved "Can I afford it?" scenario: the inputs only. Results are recalculated on every read,
    so they follow the owner's real salary, spending and cash. A null salary or spending means
    "use the live figure"."""

    __tablename__ = "loan_scenarios"
    __table_args__ = (
        CheckConstraint("down_payment >= 0 AND down_payment <= price", name="down_payment"),
        CheckConstraint("term_months >= 1", name="term"),
        Index("ix_loan_scenarios_user_id", "user_id"),
    )

    id: Mapped[str] = mapped_column(UUID, primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    price: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    down_payment: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0, server_default=text("0"))
    interest_pct: Mapped[Decimal] = mapped_column(Numeric(6, 3), nullable=False, default=0)
    term_months: Mapped[int] = mapped_column(Integer, nullable=False)
    insurance_monthly: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=0, server_default=text("0")
    )
    fuel_monthly: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0, server_default=text("0"))
    tax_yearly: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=0, server_default=text("0"))
    maintenance_monthly: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=0, server_default=text("0")
    )
    current_car_monthly: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    net_salary_monthly: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    spending_monthly: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )


class SubscriptionState(Base):
    """What the owner decided about a detected subscription (the normalised merchant name is the key).

    The subscriptions themselves are never stored: they are read from the transactions on every request,
    so a new charge or a price change shows up without any job. Only the decision is kept here."""

    __tablename__ = "subscription_states"
    __table_args__ = (
        CheckConstraint(in_list("status", SubscriptionStatus), name="status"),
        Index("ix_subscription_states_user_id", "user_id"),
    )

    user_id: Mapped[str] = mapped_column(UUID, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    cancelled_on: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, server_default=NOW
    )
