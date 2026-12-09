"""Request and response models of the agent API (`/api/agent`).

Money is exact on the server and serialized like the rest of the API (`MoneyOut`: a JSON number);
every model that carries an amount also carries its currency.
"""

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.core.money import MoneyIn, MoneyOut
from app.schemas.finance import (
    BudgetResponse,
    CategoryResponse,
    MilestoneResponse,
    RecurringExpenseResponse,
    SavingsGoalResponse,
    SplitOut,
    TransactionResponse,
)
from app.schemas.import_profile import CsvPreviewResponse
from app.schemas.imports import BatchSummary, ReviewItem
from app.schemas.loans import LoanResult, LoanScenarioOut
from app.schemas.monthly_review import Comparison, Filter, Reminder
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


# --- Categories -------------------------------------------------------------------------------


class AgentCategoryCreate(BaseModel):
    """A new expense or income category. The colour and the order come from FinPilot."""

    model_config = {"str_strip_whitespace": True}

    name: str = Field(min_length=1, max_length=100)
    type: Literal["expense", "income"] = "expense"
    parent_id: str | None = None  # one of the user's own categories of the same type
    icon: str | None = Field(default=None, max_length=50)


class CategoryWrite(CategoryResponse):
    """A category after a write: the category plus the token that takes it back."""

    undo_token: str | None = None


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
    # Why the strict gate would refuse this rule today (a payment channel as the pattern, a list of
    # merchants). Rules made before the gate can still carry such a pattern: delete or fix them.
    problems: list[str] = []


class RuleWrite(RuleOut):
    """A rule after a write: the rule plus the token that takes the change back."""

    undo_token: str | None = None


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

    @property
    def clears_category(self) -> bool:
        """`category_id` sent as an explicit null: the row ends up without a category."""
        return "category_id" in self.model_fields_set and self.category_id is None

    @model_validator(mode="after")
    def _something_to_change(self) -> "AgentTransactionUpdate":
        if (
            self.category_id is None
            and not self.clears_category
            and self.notes is None
            and self.merchant is None
        ):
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
    """`category_id: null` clears the category of the rows (they end up uncategorized)."""

    transaction_ids: list[str] = Field(min_length=1, max_length=limits.MAX_BULK_IDS)
    category_id: str | None
    override_user: bool = False
    create_rule: bool | RuleSpec = False

    @model_validator(mode="after")
    def _rule_needs_category(self) -> "AgentCategorize":
        if self.category_id is None and self.create_rule:
            raise ValueError("create_rule needs a category_id")
        return self


class AgentIds(BaseModel):
    transaction_ids: list[str] = Field(min_length=1, max_length=limits.MAX_BULK_IDS)


class TransactionWrite(BaseModel):
    transaction: TransactionResponse
    changed: list[str]
    rule_id: str | None = None
    audit_id: int | None = None
    undo_token: str | None = None  # `POST /undo` with it takes the change back (24 hours, once)


class CategorizeResult(BaseModel):
    updated: int
    unchanged: int  # already in that category
    category_id: str | None  # null when the call cleared the category
    category_name: str | None
    transaction_ids: list[str]
    rule_id: str | None = None
    audit_ids: list[int]
    undo_token: str | None = None  # null when nothing changed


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


# --- Budgets: preview and apply -----------------------------------------------------------------

BudgetPeriodName = Literal["weekly", "monthly", "yearly"]


class BudgetChange(BaseModel):
    """One line of a budget change. Name the budget with exactly ONE of `budget_id`, `category_id`,
    `category` (a name) or `overall: true` (the budget without a category)."""

    model_config = {"extra": "forbid"}

    op: Literal["set", "delete"]
    budget_id: str | None = Field(default=None, max_length=64)
    category_id: str | None = Field(default=None, max_length=64)
    category: str | None = Field(default=None, min_length=1, max_length=100)
    overall: bool = False
    amount: MoneyIn | None = Field(
        default=None,
        ge=0,
        le=limits.MAX_BUDGET_AMOUNT,
        description="The budget amount per `period`, in the budget's currency (a decimal, 2 places)",
    )
    name: str | None = Field(default=None, min_length=1, max_length=100)
    period: BudgetPeriodName | None = Field(
        default=None, description="Picks among a category's budgets; a new budget is monthly by default"
    )

    @model_validator(mode="after")
    def _shape(self) -> "BudgetChange":
        picked = [
            self.budget_id is not None,
            self.category_id is not None,
            self.category is not None,
            self.overall,
        ]
        if sum(picked) != 1:
            raise ValueError("name the budget with exactly one of budget_id, category_id, category, overall")
        if self.op == "set" and self.amount is None:
            raise ValueError("`set` needs an amount")
        if self.op == "delete" and (self.amount is not None or self.name is not None):
            raise ValueError("`delete` takes no amount or name")
        return self


class BudgetPreviewRequest(BaseModel):
    model_config = {"extra": "forbid"}

    changes: list[BudgetChange] = Field(min_length=1, max_length=limits.MAX_BUDGET_LINES)


class BudgetApplyRequest(BudgetPreviewRequest):
    diff_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    note: str | None = Field(default=None, max_length=200, description="Stored in the audit rows")


class BudgetDiffLine(BaseModel):
    index: int
    action: Literal["create", "update", "delete", "unchanged", "error"]
    budget_id: str | None = None
    name: str | None = None
    category_id: str | None = None
    category_name: str | None = None
    period: str | None = None
    currency: str | None = None
    before: MoneyOut | None = None  # the amount now (null: no such budget yet)
    after: MoneyOut | None = None  # the amount after the change (null: the budget is gone)
    before_name: str | None = None
    before_period: str | None = None
    error: str | None = None


class BudgetTotal(BaseModel):
    """The sum of all budgets as a monthly figure (weekly x 52 / 12, yearly / 12), per currency."""

    currency: str
    before: MoneyOut
    after: MoneyOut
    change: MoneyOut


class BudgetPreview(BaseModel):
    lines: list[BudgetDiffLine]
    totals: list[BudgetTotal]
    errors: list[str]
    diff_hash: str | None = Field(
        description="Pass it to `apply` unchanged; null when there are errors. It binds the user, the "
        "exact changes and the amounts they start from."
    )


class BudgetApplyResult(BaseModel):
    created: int
    updated: int
    deleted: int
    unchanged: int
    lines: list[BudgetDiffLine]
    totals: list[BudgetTotal]
    audit_ids: list[int]
    undo_token: str | None = None  # `POST /undo` takes the whole change back (24 hours, once)


# --- Undo -------------------------------------------------------------------------------------


class UndoRequest(BaseModel):
    token: str = Field(min_length=8, max_length=80)


class UndoRow(BaseModel):
    entity_type: Literal[
        "transaction", "rule", "budget", "category", "recurring", "goal", "milestone", "loan_scenario"
    ]
    id: str
    # restored: back to its earlier state; removed: a rule the change created is switched off;
    # changed_since: touched after the change, left as it is; gone: no longer exists
    status: Literal["restored", "removed", "changed_since", "gone"]
    fields: list[str] = Field(
        default_factory=list
    )  # restored: what was put back; changed_since: what differs


class UndoResult(BaseModel):
    action: str  # what the undone change was (transaction.categorize, rule.update, ...)
    restored: int
    refused: int
    rows: list[UndoRow]


# --- Advisor tools: recurring payments, goals, loan scenarios, portfolio depth, net worth, signals ----------------

RecurringFrequency = Literal["weekly", "monthly", "quarterly", "yearly"]


class AgentRecurringDetected(BaseModel):
    """What the dashboard's detector proposes (at least three payments at a regular interval, similar amounts)."""

    merchant: str
    amount: MoneyOut  # average of the payments
    currency: str
    frequency: str
    last_date: dt.date
    next_due_date: dt.date  # last date plus one period
    occurrences: int
    confidence: Literal["low", "medium", "high"]  # 3 payments: low, 4 or 5: medium, 6 or more: high


class AgentRecurringCreate(BaseModel):
    """Track a bill or subscription. Either give `name`, `amount` and `next_due_date`, or name a detected
    candidate with `from_detected` (its merchant, from `GET /recurring/detected`): its amount, currency,
    frequency and next date are taken from it unless the body sets them."""

    model_config = {"str_strip_whitespace": True}

    name: str | None = Field(default=None, min_length=1, max_length=100)
    amount: MoneyIn | None = Field(default=None, gt=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    frequency: RecurringFrequency | None = None
    next_due_date: dt.date | None = None
    category_id: str | None = None
    from_detected: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def _complete(self) -> "AgentRecurringCreate":
        if self.from_detected is None and (
            self.name is None or self.amount is None or self.next_due_date is None
        ):
            raise ValueError("give name, amount and next_due_date, or from_detected")
        return self


class AgentRecurringUpdate(BaseModel):
    """Fields to change; one at least. `category_id: null` clears the category; the others cannot be null."""

    model_config = {"str_strip_whitespace": True}

    name: str | None = Field(default=None, min_length=1, max_length=100)
    amount: MoneyIn | None = Field(default=None, gt=0)
    frequency: RecurringFrequency | None = None
    next_due_date: dt.date | None = None
    category_id: str | None = None
    active: bool | None = None

    @model_validator(mode="after")
    def _some_change(self) -> "AgentRecurringUpdate":
        given = self.model_fields_set
        if not given:
            raise ValueError("give at least one field to change")
        for name in given - {"category_id"}:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class RecurringWrite(RecurringExpenseResponse):
    """A recurring payment after a write (for a delete: as it was) plus the token that takes it back."""

    undo_token: str | None = None


class AgentGoalCreate(BaseModel):
    model_config = {"str_strip_whitespace": True}

    name: str = Field(min_length=1, max_length=100)
    target_amount: MoneyIn = Field(gt=0)
    target_date: dt.date | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)


class AgentGoalUpdate(BaseModel):
    """Fields to change; one at least. `target_date: null` removes the date; the others cannot be null."""

    model_config = {"str_strip_whitespace": True}

    name: str | None = Field(default=None, min_length=1, max_length=100)
    target_amount: MoneyIn | None = Field(default=None, gt=0)
    target_date: dt.date | None = None

    @model_validator(mode="after")
    def _some_change(self) -> "AgentGoalUpdate":
        given = self.model_fields_set
        if not given:
            raise ValueError("give at least one field to change")
        for name in given - {"target_date"}:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class GoalWrite(SavingsGoalResponse):
    undo_token: str | None = None


class AgentMilestoneCreate(BaseModel):
    model_config = {"str_strip_whitespace": True}

    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    target_date: dt.date | None = None
    target_net_worth: MoneyIn | None = Field(default=None, gt=0)
    target_savings: MoneyIn | None = Field(default=None, gt=0)


class MilestoneWrite(AgentMilestone):
    undo_token: str | None = None


class AgentLoanResult(LoanResult):
    """The dashboard's loan result plus what an adviser compares it with. A share is null when its
    base (income or free cash flow) is not above zero. "Income" is the average net salary (lines in the
    Salary category), "free cash flow" is that minus average spending (`free_before`)."""

    currency: str  # the user's base currency: the scenario has no currency of its own
    price: MoneyOut
    total_paid_to_lender: MoneyOut  # price plus total interest
    total_cost_with_running: MoneyOut  # that plus the running costs over the whole term
    instalment_share_of_income_pct: MoneyOut | None
    total_monthly_share_of_income_pct: MoneyOut | None
    instalment_share_of_free_cash_flow_pct: MoneyOut | None
    total_monthly_share_of_free_cash_flow_pct: MoneyOut | None


class AgentLoanScenario(LoanScenarioOut):
    result: AgentLoanResult


class LoanScenarioWrite(AgentLoanScenario):
    undo_token: str | None = None


class AllocationSlice(BaseModel):
    key: str  # asset type, currency or symbol
    label: str
    value: MoneyOut  # market value in the base currency
    weight_pct: MoneyOut  # share of the invested value (cash excluded)
    holdings: int


class PortfolioAllocation(BaseModel):
    """The dashboard's valuation grouped three ways. Weights are of the invested value; cash is separate."""

    base_currency: str
    invested_value: MoneyOut
    cash_balance: MoneyOut
    by_asset_type: list[AllocationSlice]
    by_currency: list[AllocationSlice]  # the currency each holding is quoted in
    by_holding: list[AllocationSlice]
    warnings: list[str] = Field(default_factory=list)


class PerformancePeriod(BaseModel):
    """Change over one period of the value timeline. `pnl_change` is the gain without deposits and
    withdrawals (value change minus net contributions); `pnl_change_pct` is it over the start value plus
    contributions (null when that is not above zero)."""

    period: Literal["1m", "3m", "6m", "ytd", "1y", "all"]
    from_date: str
    to_date: str
    value_start: MoneyOut
    value_end: MoneyOut
    value_change: MoneyOut
    net_contributions: MoneyOut
    pnl_change: MoneyOut
    pnl_change_pct: MoneyOut | None


class TimelinePoint(BaseModel):
    date: str
    value: MoneyOut
    cost: MoneyOut
    pnl: MoneyOut


class PortfolioPerformance(BaseModel):
    base_currency: str
    first_date: str | None
    last_date: str | None
    periods: list[PerformancePeriod]  # a period longer than the history is absent
    timeline: list[
        TimelinePoint
    ]  # at most 120 points, always the first and the last; empty without `timeline=true`
    timeline_points_total: int


class NetWorthMonth(BaseModel):
    month: str  # 2026-03
    date: str  # the last day of the month with data
    net_worth: MoneyOut
    portfolio: MoneyOut
    bank: MoneyOut
    cash: MoneyOut
    card: MoneyOut  # negative: what a card owes
    held: MoneyOut
    change: MoneyOut | None  # against the month before shown
    running: bool  # the user's current month, not over yet


class NetWorthHistory(BaseModel):
    currency: str
    first_snapshot: str | None  # the portfolio counts 0 before this date
    months: list[NetWorthMonth]  # oldest first


class Signal(BaseModel):
    """One thing worth raising unprompted. `key` is stable for the same fact, so a caller can remember
    what it raised; it changes when the fact does (a new amount, a new month)."""

    key: str
    kind: Literal[
        "budget_near_limit",
        "budget_exceeded",
        "price_change",
        "new_subscription",
        "large_payment",
        "income_missing",
        "low_balance",
    ]
    severity: Literal["info", "warning", "alert"]
    message: str
    ids: dict[str, str | list[str]]  # what to drill into: budget_id, recurring_id, transaction_id, ...


class SignalsResponse(BaseModel):
    as_of: dt.date
    signals: list[Signal]  # alert first, then warning, then info; by key within a level


# --- Transaction provenance and bulk lookup -----------------------------------------------------


class ProvenanceBatch(BaseModel):
    id: str
    file_name: str  # sanitized: letters, digits and . _ - only
    connector: str
    period_start: dt.date | None
    period_end: dt.date | None
    reconciliation: str


class ProvenanceNotification(BaseModel):
    id: str
    source: str
    received_at: dt.datetime
    status: str  # never the raw text


class MergeEvent(BaseModel):
    """One time a statement line (or a review action) changed this row."""

    at: dt.datetime | None
    event: str  # merged | stand_in_replaced | voided | reverted | swapped | ...
    batch_id: str | None = None
    replaced: dict[str, dict[str, Any]] = Field(
        default_factory=dict
    )  # field -> {"was": ..., "now": ...}, only fields that differ
    why: dict[str, Any] = Field(default_factory=dict)  # match score, reasons and review reason
    estimate_replaced: dict[str, Any] | None = None


class Provenance(BaseModel):
    source: str
    source_refs: dict[str, str]
    external_ref: str | None
    category_source: str | None
    notes_source: str | None
    amount_estimated: bool
    original_amount: MoneyOut | None
    original_currency: str | None
    fx_rate: MoneyOut | None
    import_batch: ProvenanceBatch | None
    notifications: list[ProvenanceNotification]
    merge_history: list[MergeEvent]
    card_statement_id: str | None
    transfer_peer_id: str | None
    review_reason: str | None


class BankText(BaseModel):
    """Exactly what the bank sent for this line (nothing cleaned), for the detail sheet's
    "From the bank" section. Fields the bank did not send are null."""

    description: str
    merchant_raw: str | None
    counterparty_name: str | None
    counterparty_iban: str | None
    booking_date: dt.date | None
    value_date: dt.date | None
    imported_at: dt.datetime | None  # when the import batch that brought the line ran


class AgentTransactionDetail(TransactionResponse):
    """A transaction as the lists show it plus where it came from and how it is split."""

    provenance: Provenance
    splits: list[SplitOut] = Field(default_factory=list)  # empty = not split


class DashboardTransactionDetail(AgentTransactionDetail):
    """The detail sheet's answer: the agent's detail plus what the bank sent. Dashboard only: the
    agent and LLM paths never get bank-controlled text through `AgentTransactionDetail`."""

    bank: BankText | None = None


class TransactionLookup(BaseModel):
    transaction_ids: list[str] = Field(min_length=1, max_length=limits.MAX_BULK_IDS)


class LookupResult(BaseModel):
    items: list[TransactionResponse]
    missing: list[str]  # ids that are unknown or belong to someone else (never told apart)


# --- Overview ---------------------------------------------------------------------------------


class OverviewSpending(BaseModel):
    month: str
    from_date: dt.date
    to_date: dt.date
    as_of: dt.date
    in_progress: bool
    currency: str
    income: MoneyOut
    spending: MoneyOut
    net: MoneyOut
    estimated_spending: MoneyOut
    transaction_count: int
    income_filter: Filter
    spending_filter: Filter
    pace_vs_trailing_3m: Comparison  # the same elapsed days of each of the previous three months, averaged
    pace_vs_last_year: Comparison


class OverviewBudgetPace(BaseModel):
    """All monthly budgets in the base currency together, against how much of the month has passed."""

    budget_total: MoneyOut
    spent: MoneyOut
    pct_used: MoneyOut
    pct_of_month_elapsed: MoneyOut
    status: Literal["ok", "watch", "over"]


class OverviewBudget(BaseModel):
    budget_id: str
    name: str
    currency: str
    limit: MoneyOut
    spent: MoneyOut
    remaining: MoneyOut
    pct_used: MoneyOut
    status: Literal["ok", "watch", "over"]  # over: spent above the limit; watch: 80 % or more used
    filter: Filter


class OverviewCard(BaseModel):
    account_id: str
    name: str
    currency: str
    owed: MoneyOut  # = owed_booked + owed_pending
    owed_booked: MoneyOut
    owed_pending: MoneyOut
    owed_estimated: MoneyOut  # the part of owed_pending whose amount is only an estimate
    next_bill_date: dt.date | None  # the last bill's day of month, one month on; null without a bill
    pending_filter: Filter
    estimated_filter: Filter


class OverviewWaiting(BaseModel):
    review_total: int
    review_by_kind: dict[str, int]  # `GET /review?kind=` lists them
    missing_statements: list[Reminder]
    mail_connection_failing: bool


class OverviewNetWorth(BaseModel):
    currency: str
    net_worth: MoneyOut  # portfolio value plus bank balances minus card debt (the dashboard's number)
    portfolio_value: MoneyOut
    portfolio_pnl: MoneyOut  # unrealized result against cost
    portfolio_pnl_pct: MoneyOut
    bank_card_change_month: MoneyOut  # sum of the rows dated in the month on bank and card accounts
    change_account_ids: list[str]  # reproduce: `GET /transactions?account_id=...&from_date=...&to_date=...`


class OverviewAccount(BaseModel):
    account_id: str
    name: str
    type: str
    currency: str
    complete_through: str | None  # the last day proven complete by balanced statements


class AgentOverview(BaseModel):
    spending: OverviewSpending
    budget_pace: OverviewBudgetPace | None
    budgets: list[OverviewBudget]
    cards: list[OverviewCard]
    waiting: OverviewWaiting
    latest_transactions: list[TransactionResponse]
    latest_filter: Filter
    net_worth: OverviewNetWorth
    accounts: list[OverviewAccount]
    notes: list[str]


class AgentCard(BaseModel):
    account_id: str
    name: str
    currency: str
    owed: MoneyOut
    owed_booked: MoneyOut
    owed_pending: MoneyOut
    owed_estimated: MoneyOut
    next_bill_date: dt.date | None
    pending_filter: Filter
    estimated_filter: Filter
    latest_bill: CardBill | None


# --- Statement preview ------------------------------------------------------------------------


class PreviewStatement(BaseModel):
    part_index: int
    ok: bool  # false: this statement would be refused (see `error`)
    error: str | None = None
    account_id: str | None = None  # null when the file would create the account
    would_create_account: bool = False
    period_start: str | None = None
    period_end: str | None = None
    rows_total: int = 0
    would_add: int = 0
    would_merge_into_pending: int = 0
    would_skip_duplicate: int = 0
    would_flag_for_review: int = 0
    would_void_pending: int = 0  # pending rows the statement does not contain (statement authority)
    reconciliation: str = "not_applicable"  # balanced | unverified | mismatch | gap | not_applicable
    reconciliation_diff: MoneyOut | None = None
    review_reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class StatementPreview(BaseModel):
    """What importing the file would do. Nothing was written: the pipeline ran in a transaction that was rolled back."""

    dry_run: Literal[True] = True
    filename: str
    connector: str
    format: str
    duplicate_file: bool  # the same file was imported before: importing it again does nothing
    recognized: bool = True  # false: no connector knows this CSV; `csv_layout` helps to build a `mapping`
    csv_layout: CsvPreviewResponse | None = (
        None  # delimiter, encoding, header and first rows (unrecognized CSV only)
    )
    statements: list[PreviewStatement]
