import datetime as dt
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.core.money import MoneyIn, MoneyOut


class AccountBalance(BaseModel):
    id: str
    name: str
    type: str
    currency: str
    balance: MoneyOut | None = Field(
        default=Decimal(0),
        description="Available balance: booked plus pending transactions, void rows excluded.",
    )
    # "paid_in": the sum sent to a pension-like account, not a market value; "entered": a value the
    # user stated. Absent for every other account.
    basis: str | None = None

    model_config = {"from_attributes": True}


class RecentTransaction(BaseModel):
    id: str
    date: str
    merchant: str
    amount: MoneyOut
    currency: str
    category_name: str | None = None

    model_config = {"from_attributes": True}


class OverviewResponse(BaseModel):
    display_name: str
    net_worth: MoneyOut
    portfolio_value: MoneyOut
    portfolio_pnl: MoneyOut
    portfolio_pnl_pct: MoneyOut
    accounts: list[AccountBalance]
    recent_transactions: list[RecentTransaction]
    budget_health: list[dict]


# --- Accounts (shared between dashboard + agent surfaces) ---


class HeldFigures(BaseModel):
    """A pension-like account: what it is worth, what was paid in, and the result once a value was entered."""

    basis: str  # "paid_in" until the owner states a value, then "entered"
    value: MoneyOut
    paid_in: MoneyOut
    gain: MoneyOut | None = None
    return_pct: MoneyOut | None = None


class AccountOut(BaseModel):
    """One account with its computed balance, used by both
    the dashboard account list and the agent's read-only account view."""

    id: str
    name: str
    type: str
    currency: str
    balance: MoneyOut = Field(
        description="Available balance: booked plus pending transactions, void rows excluded."
    )
    balance_date: str | None = Field(
        default=None,
        description="Date of the account's opening balance (the balance before its first known booked transaction), not of `balance`.",
    )
    booked_balance: MoneyOut | None = None
    available_balance: MoneyOut | None = None
    owed: MoneyOut | None = None  # cards: what is owed (minus the available balance)
    owed_pending: MoneyOut | None = None  # cards: the part of `owed` from pending purchases
    owed_confirmed: MoneyOut | None = None  # cards: `owed` without pending purchases
    owed_estimated: MoneyOut | None = None  # cards: the part of `owed_pending` whose amount is an estimate
    settlement_account_id: str | None = None  # cards: the bank account that pays the bill
    reconciled_through: str | None = None  # last day proven complete by balanced statements
    settlement_patterns: list[str] | None = None
    held: HeldFigures | None = None


class AccountValueRequest(BaseModel):
    value: MoneyIn
    date: dt.date | None = None  # default: today


class SetBalanceRequest(BaseModel):
    balance: MoneyIn


class SetBalanceResponse(BaseModel):
    status: str
    previous_balance: MoneyOut | None
    new_balance: MoneyOut
    balance_date: str


class CreditCardAccountResponse(BaseModel):
    id: str
    name: str
    currency: str
    settlement_patterns: list[str] | None = None
    counterparty_ibans: list[str] | None = None
    settlement_account_id: str | None = None

    model_config = {"from_attributes": True}


class SettlementPatternsRequest(BaseModel):
    patterns: list[Annotated[str, Field(max_length=200)]] | None = Field(default=None, max_length=50)


class ReserveOut(BaseModel):
    """Cash on the bank accounts against usual monthly spending, and the target in months."""

    cash: MoneyOut
    spending: MoneyOut  # average per month over the last six complete months
    months: MoneyOut | None  # null while there is no spending to measure against
    target_months: MoneyOut
    target_amount: MoneyOut
    state: str  # low | building | reached | unknown


class ReserveTarget(BaseModel):
    target_months: Annotated[Decimal, Field(gt=0, le=120, decimal_places=1)]


class CardGapMonth(BaseModel):
    month: str  # YYYY-MM
    amount: MoneyOut  # card spending not itemised yet, positive


class AccountCreate(BaseModel):
    """A bank or cash account added by hand (a statement import can create others by their IBAN)."""

    name: str = Field(min_length=1, max_length=100)
    kind: Literal["bank", "cash"] = "bank"
    currency: str | None = Field(default=None, max_length=3)
    iban: str | None = Field(default=None, max_length=42)
    opening_balance: MoneyIn | None = None
