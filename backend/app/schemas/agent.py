"""Request and response models of the agent API (`/api/agent`).

Money is exact on the server and serialized like the rest of the API (`MoneyOut`: a JSON number);
every model that carries an amount also carries its currency.
"""

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.core.money import MoneyIn, MoneyOut
from app.schemas.finance import BudgetResponse, MilestoneResponse, TransactionResponse
from app.schemas.imports import BatchSummary, ReviewItem
from app.services.agent import limits


class Page[T](BaseModel):
    """One page of a list. Ordering is stable (documented per route), so `offset` never skips or repeats."""

    items: list[T]
    total: int
    limit: int
    offset: int
    next_offset: int | None = None

    @classmethod
    def of(cls, items: list[T], total: int, limit: int, offset: int) -> "Page[T]":
        more = offset + len(items) < total
        return cls(
            items=items, total=total, limit=limit, offset=offset, next_offset=offset + limit if more else None
        )


# --- Rules ------------------------------------------------------------------------------------

MatchFieldName = Literal["description", "merchant_raw", "counterparty_name", "counterparty_iban"]
MatchTypeName = Literal["contains", "equals", "prefix", "regex"]


class RuleSpec(BaseModel):
    """A rule created from a correction: lines whose `match_field` matches `pattern` get the category."""

    match_field: MatchFieldName = "merchant_raw"
    match_type: MatchTypeName = "contains"
    pattern: str = Field(min_length=1, max_length=255)


class RuleCreate(RuleSpec):
    category_id: str
    account_id: str | None = None
    amount_min: MoneyIn | None = None
    amount_max: MoneyIn | None = None
    priority: int = Field(default=100, ge=0, le=10000)


class RuleUpdate(BaseModel):
    match_field: MatchFieldName | None = None
    match_type: MatchTypeName | None = None
    pattern: str | None = Field(default=None, min_length=1, max_length=255)
    category_id: str | None = None
    account_id: str | None = None
    amount_min: MoneyIn | None = None
    amount_max: MoneyIn | None = None
    priority: int | None = Field(default=None, ge=0, le=10000)
    enabled: bool | None = None  # true brings a deleted (or timed-out) rule back


class RuleOut(BaseModel):
    id: str
    match_field: str
    match_type: str
    pattern: str
    category_id: str | None
    category_name: str | None = None
    account_id: str | None
    amount_min: MoneyOut | None
    amount_max: MoneyOut | None
    priority: int
    created_by: str
    hit_count: int
    last_hit_at: dt.datetime | None
    enabled: bool
    disabled_reason: str | None
    created_at: dt.datetime


# --- Transactions -----------------------------------------------------------------------------


class AgentTransactionUpdate(BaseModel):
    """Change one transaction. Only this row changes (never "all with the same merchant").

    A category or notes a person set stay unless `override_user` is true. `create_rule` also stores a
    rule from the correction (`true` derives it from the row's raw merchant text)."""

    category_id: str | None = None
    notes: str | None = Field(default=None, max_length=limits.MAX_NOTES)
    merchant: str | None = Field(default=None, min_length=1, max_length=255)
    override_user: bool = False
    create_rule: bool | RuleSpec = False

    @model_validator(mode="after")
    def _something_to_change(self) -> "AgentTransactionUpdate":
        if self.category_id is None and self.notes is None and self.merchant is None:
            raise ValueError("Give a category_id, notes or merchant to change")
        if self.create_rule and self.category_id is None:
            raise ValueError("create_rule needs a category_id")
        return self


class AgentTransactionCreate(BaseModel):
    """A manual entry on a cash account (bank and card accounts are filled by statements and notifications)."""

    account_id: str
    date: dt.date
    merchant: str = Field(min_length=1, max_length=255)
    amount: MoneyIn  # negative = money out
    currency: str | None = None  # the account's currency when left out; must equal it
    category_id: str | None = None
    notes: str | None = Field(default=None, max_length=limits.MAX_NOTES)

    @model_validator(mode="after")
    def _not_zero(self) -> "AgentTransactionCreate":
        if self.amount == 0:
            raise ValueError("amount must not be zero")
        return self


class AgentCategorize(BaseModel):
    transaction_ids: list[str] = Field(min_length=1, max_length=limits.MAX_BULK_IDS)
    category_id: str
    override_user: bool = False
    create_rule: bool | RuleSpec = False


class AgentIds(BaseModel):
    transaction_ids: list[str] = Field(min_length=1, max_length=limits.MAX_BULK_IDS)


class TransactionWrite(BaseModel):
    transaction: TransactionResponse
    changed: list[str]
    rule_id: str | None = None
    audit_id: int | None = None


class CategorizeResult(BaseModel):
    updated: int
    unchanged: int  # already in that category
    category_id: str
    category_name: str
    transaction_ids: list[str]
    rule_id: str | None = None
    audit_ids: list[int]


class DeleteResult(BaseModel):
    deleted: int
    transaction_ids: list[str]
    restore: str = (
        "POST /api/agent/review/{transaction_id}/resolve with kind=deleted_transaction, action=restore"
    )
    audit_ids: list[int]


# --- Review -----------------------------------------------------------------------------------


class ReviewResolve(BaseModel):
    """Resolve one review item. `kind` is the item's kind in the queue, `action` one of its actions."""

    kind: Literal["transaction", "deleted_transaction", "expired_pending", "notification"]
    action: Literal["restore", "dismiss", "move_to_booked", "swap_match", "assign_account"]
    with_id: str | None = None  # swap_match: the other transaction (default: the recorded competitor)
    account_id: str | None = None  # assign_account
    confirm_duplicate: bool = False  # restore even though a booked row for the same payment exists


class ReviewResolved(BaseModel):
    kind: str
    action: str
    id: str
    status: str | None = None
    related_ids: list[str] = Field(default_factory=list)
    audit_id: int | None = None


# --- Audit ------------------------------------------------------------------------------------


class AuditEntry(BaseModel):
    id: int
    at: dt.datetime
    action: str
    entity_type: str | None
    entity_id: str | None
    agent_key_id: str | None
    agent_key_name: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None


# --- Cards ------------------------------------------------------------------------------------


class CardBill(BaseModel):
    id: str
    card_account_id: str
    card_name: str | None = None
    currency: str | None = None
    bill_date: dt.date
    amount_due: MoneyOut
    items_total: MoneyOut | None
    difference: MoneyOut | None
    covered_from: dt.date | None
    covered_to: dt.date | None
    status: str  # matched | mismatch | manual
    item_count: int
    explanation: dict[str, Any] = Field(default_factory=dict)


# --- Lists whose dashboard shape has no currency: the agent versions carry it -------------------


class AgentBudget(BudgetResponse):
    currency: str


class AgentMilestone(MilestoneResponse):
    currency: str  # the user's base currency: milestones have no currency of their own


class AgentBatchSummary(BatchSummary):
    currency: str | None = None  # of the account the statement belongs to


class AgentReviewItem(ReviewItem):
    currency: str | None = None  # of the item's account, when it has one
