from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.core.money import MoneyIn, MoneyOut, default_currency

# --- Categories ---
HEX_COLOR = r"^#[0-9a-fA-F]{6}$"  # the column is CHAR(7)


class CategoryCreate(BaseModel):
    name: str
    type: Literal["income", "expense", "transfer"] = "expense"
    icon: str | None = Field(default=None, max_length=50)
    color: str | None = Field(default=None, pattern=HEX_COLOR)
    color_index: int | None = Field(default=None, ge=0, le=5)  # data hue; left out = least used
    parent_id: str | None = None


class CategoryUpdate(BaseModel):
    """Fields left out stay as they are."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    icon: str | None = Field(default=None, max_length=50)
    color: str | None = Field(default=None, pattern=HEX_COLOR)
    color_index: int | None = Field(default=None, ge=0, le=5)


class CategoryResponse(BaseModel):
    id: str
    name: str
    type: str
    icon: str | None
    color: str | None
    color_index: int | None = None  # one of the six data hues (0 to 5)
    parent_id: str | None

    model_config = {"from_attributes": True}


# --- Transactions ---
class TransactionCreate(BaseModel):
    account_id: str
    date: date
    merchant: str
    amount: MoneyIn
    currency: str = Field(default_factory=default_currency)
    original_amount: MoneyIn | None = None
    original_currency: str | None = None
    category_id: str | None = None
    notes: str | None = None


class TransactionResponse(BaseModel):
    id: str
    account_id: str
    date: date
    merchant: str
    amount: MoneyOut
    currency: str
    original_amount: MoneyOut | None
    original_currency: str | None
    # True while `amount` is an estimate (about CHF 19.40) that the statement line will replace.
    amount_estimated: bool = False
    category_id: str | None
    category_name: str | None = None
    parent_category_name: str | None = None
    notes: str | None
    external_ref: str | None
    created_at: datetime
    status: str = "booked"  # pending | booked | void
    kind: str = "regular"  # regular | transfer | settlement | adjustment
    needs_review: bool = False
    split_count: int = 0  # allocations of a split transaction; 0 = not split
    # Only on the answer to a bulk re-categorise: how many other transactions were left alone because
    # they are split (a split is a decision about that one payment).
    bulk_skipped_split: int = 0
    # ... and how many other transactions of the same merchant got the new category with it.
    bulk_changed: int = 0

    model_config = {"from_attributes": True}


class ActivityTransactionResponse(TransactionResponse):
    """The dashboard list row: the base row plus the bank's own text (cut short) for the muted second
    line. Dashboard only. The base `TransactionResponse` reaches the agent, MCP and LLM paths and must
    never carry text a bank or a payer controls."""

    description: str = ""
    merchant_raw: str | None = None
    counterparty_name: str | None = None
    # Who set the category and how sure the classifier was: what an Undo of a bulk category change puts back.
    category_source: str | None = None
    category_confidence: float | None = None
    # A bookkeeping row the system derived (a card bill payment stand-in, "card spending not
    # itemised"), not a line from a bank or a card. The list keeps these out of the pending group.
    derived: bool = False

    @field_validator("description", "merchant_raw", "counterparty_name", mode="before")
    @classmethod
    def _cut(cls, v: object) -> object:
        return v[:400] if isinstance(v, str) else v


class TransactionUpdate(BaseModel):
    category_id: str | None = None
    notes: str | None = None
    merchant: str | None = None
    apply_merchant_to_all: bool = True  # Apply merchant rename to all matching
    apply_category_to_all: bool = True  # Apply category change to all matching
    description_filter: str | None = None  # Only apply to transactions whose notes contain this


# --- Split transactions ---
class SplitPartIn(BaseModel):
    category_id: str
    amount: MoneyIn = Field(
        gt=0, description="the part, as a positive amount; the sign follows the transaction"
    )
    note: str | None = Field(default=None, max_length=200)


class SplitsIn(BaseModel):
    """The whole split: the parts must add up to the transaction's amount to the cent."""

    parts: list[SplitPartIn] = Field(min_length=2, max_length=20)


class SplitOut(BaseModel):
    id: str
    category_id: str
    category_name: str | None = None
    amount: MoneyOut  # positive, a part of the transaction's absolute amount
    note: str | None = None


# --- Budgets ---
class BudgetCreate(BaseModel):
    name: str
    category_id: str | None = None
    amount: MoneyIn
    period: Literal["weekly", "monthly", "yearly"] = "monthly"
    start_date: date
    end_date: date | None = None


class BudgetBulkCreate(BaseModel):
    """Several budgets in one request (the plan-from-averages step); all are created or none."""

    budgets: list[BudgetCreate] = Field(min_length=1, max_length=100)


class BudgetBulkDelete(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=100)


class BudgetUpdate(BaseModel):
    """Fields left out stay as they are; `category_id: null` makes the budget an overall one."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    category_id: str | None = None
    amount: MoneyIn | None = Field(default=None, ge=0)
    period: Literal["weekly", "monthly", "yearly"] | None = None
    end_date: date | None = None


class BudgetMove(BaseModel):
    """Move part of one budget's amount to another, in one step."""

    from_id: str
    to_id: str
    amount: MoneyIn = Field(gt=0)
    month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="YYYY-MM")


class BudgetResponse(BaseModel):
    id: str
    name: str
    category_id: str | None
    category_name: str | None = None
    amount: MoneyOut
    period: str
    start_date: date
    end_date: date | None
    spent: MoneyOut = Decimal(0)
    remaining: MoneyOut = Decimal(0)
    pct_used: MoneyOut = Decimal(0)
    # How the spending in the period is spread: the number of payments and on how many different days.
    # A projection is only fair for spending that is spread out (see the budget status on the client).
    payment_count: int = 0
    payment_days: int = 0

    model_config = {"from_attributes": True}


# --- Savings Goals ---
class SavingsGoalCreate(BaseModel):
    name: str
    target_amount: MoneyIn
    current_amount: MoneyIn = Decimal(0)
    target_date: date | None = None
    currency: str = Field(default_factory=default_currency)


class SavingsGoalUpdate(BaseModel):
    current_amount: MoneyIn | None = None
    target_amount: MoneyIn | None = None
    target_date: date | None = None
    name: str | None = None


class SavingsGoalResponse(BaseModel):
    id: str
    name: str
    target_amount: MoneyOut
    current_amount: MoneyOut
    target_date: date | None
    currency: str
    progress_pct: MoneyOut = Decimal(0)
    created_at: datetime

    model_config = {"from_attributes": True}


# --- Milestones ---
class MilestoneCreate(BaseModel):
    name: str
    description: str | None = None
    target_date: date | None = None
    target_net_worth: MoneyIn | None = None
    target_savings: MoneyIn | None = None


class MilestoneResponse(BaseModel):
    id: str
    name: str
    description: str | None
    target_date: date | None
    target_net_worth: MoneyOut | None
    target_savings: MoneyOut | None
    achieved: bool
    achieved_at: datetime | None

    model_config = {"from_attributes": True}


# --- Recurring Expenses ---
class RecurringExpenseCreate(BaseModel):
    name: str
    amount: MoneyIn
    currency: str = Field(default_factory=default_currency)
    frequency: Literal["weekly", "monthly", "quarterly", "yearly"] = "monthly"
    next_due_date: date
    category_id: str | None = None


class RecurringExpenseResponse(BaseModel):
    id: str
    name: str
    amount: MoneyOut
    currency: str
    frequency: str
    next_due_date: date
    category_id: str | None
    category_name: str | None = None
    active: bool

    model_config = {"from_attributes": True}


class RecurringExpenseUpdate(BaseModel):
    name: str | None = None
    amount: MoneyIn | None = None
    currency: str | None = None
    frequency: Literal["weekly", "monthly", "quarterly", "yearly"] | None = None
    next_due_date: date | None = None
    category_id: str | None = None
    active: bool | None = None


# --- Recurring detection (auto-suggested from transaction history) ---
class RecurringSuggestionResponse(BaseModel):
    merchant: str
    amount: MoneyOut
    currency: str
    frequency: str
    next_due_date: date
    last_date: date
    occurrences: int


# --- Cash Flow ---
class CashFlowMonth(BaseModel):
    month: str
    income: MoneyOut
    expenses: MoneyOut
    net: MoneyOut


# --- Transfers between own accounts ---
class TransferCreate(BaseModel):
    from_account_id: str = Field(max_length=64)
    to_account_id: str = Field(max_length=64)
    amount: MoneyIn = Field(gt=0)  # positive: the amount that leaves the first account
    date: date
    notes: str | None = Field(default=None, max_length=1000)


class TransferResponse(BaseModel):
    """The pair of legs: `id` is the id of the outgoing leg and the handle for deleting."""

    id: str
    created: bool  # false when an Idempotency-Key repeat returned the existing transfer
    out_leg: TransactionResponse
    in_leg: TransactionResponse
