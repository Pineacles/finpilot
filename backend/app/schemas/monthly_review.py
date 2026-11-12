"""Response models of `GET /api/agent/monthly-review` and `GET /api/agent/reminders`.

Every number can be reproduced: a `filter` is a set of query parameters for `GET /api/agent/transactions`
(or `transaction_ids` name the rows), and the transactions it returns add up to the number. Amounts
are `MoneyOut` (JSON numbers) with the currency next to them.
"""

import datetime as dt

from pydantic import BaseModel, Field

from app.core.money import MoneyOut

Filter = dict[str, str]


class Comparison(BaseModel):
    """This month against a baseline: `change = amount - baseline`, `change_pct` is empty for a zero baseline."""

    baseline: MoneyOut
    change: MoneyOut
    change_pct: MoneyOut | None
    filters: list[Filter] = Field(
        default_factory=list
    )  # the windows the baseline adds up (average: of three)


class Totals(BaseModel):
    income: MoneyOut
    spending: MoneyOut  # refunds on cards count negatively; transfers, settlements, void rows never count
    net: MoneyOut
    estimated_spending: MoneyOut  # the part of `spending` that is still an estimate (live foreign purchase)
    transaction_count: int
    income_filter: Filter
    spending_filter: Filter
    spending_vs_last_year: Comparison
    spending_vs_trailing_3m_avg: Comparison


class CategoryLine(BaseModel):
    category_id: str | None
    name: str
    spent: MoneyOut
    estimated: MoneyOut
    count: int
    filter: Filter
    vs_last_year: Comparison
    vs_trailing_3m_avg: Comparison


class MerchantLine(BaseModel):
    merchant: str
    spent: MoneyOut
    count: int
    transaction_ids: list[str]  # up to 25, newest first


class UnusualLine(BaseModel):
    transaction_id: str
    date: dt.date
    merchant: str
    amount: MoneyOut
    currency: str
    category_name: str | None
    estimated: bool
    rule: str  # large_for_category | new_merchant_large
    baseline: MoneyOut | None  # the category's median spend (large_for_category)
    factor: MoneyOut | None  # amount / baseline


class BudgetLine(BaseModel):
    budget_id: str
    name: str
    category_id: str | None
    currency: str
    limit: MoneyOut
    spent: MoneyOut
    remaining: MoneyOut
    pct_used: MoneyOut
    status: str  # ok | near_limit | exceeded
    filter: Filter


class SubscriptionLine(BaseModel):
    merchant: str
    amount: MoneyOut
    currency: str
    frequency: str
    previous_amount: MoneyOut | None = None  # price_changed
    expected_on: dt.date | None = None  # missing
    transaction_ids: list[str]


class Subscriptions(BaseModel):
    new: list[SubscriptionLine]
    missing: list[SubscriptionLine]
    price_changed: list[SubscriptionLine]


class CardOwedLine(BaseModel):
    account_id: str
    name: str
    currency: str
    owed: MoneyOut
    owed_pending: MoneyOut
    owed_confirmed: MoneyOut
    owed_estimated: MoneyOut  # the part of owed_pending whose amount is an estimate


class BillCheckLine(BaseModel):
    statement_id: str
    card_account_id: str
    card_name: str | None
    currency: str | None
    bill_date: dt.date
    amount_due: MoneyOut
    items_total: MoneyOut | None
    difference: MoneyOut | None
    status: str  # matched | mismatch | manual


class SilentFeedLine(BaseModel):
    account_id: str
    name: str
    last_notification_at: dt.datetime | None
    silent_days: int
    statement_transaction_ids: list[str]  # booked statement rows in the silent window


class CountWithFilter(BaseModel):
    count: int
    filter: Filter
    transaction_ids: list[str] = Field(default_factory=list)  # up to 25


class UnreconciledLine(BaseModel):
    account_id: str
    name: str
    reconciled_through: dt.date | None
    expected_through: dt.date


class DataQuality(BaseModel):
    uncategorized: CountWithFilter
    needs_review: CountWithFilter
    unparsed_notifications: int
    unrouted_notifications: int
    batches_not_balanced: int  # committed statements whose check is `mismatch` or `gap`
    unreconciled_accounts: list[UnreconciledLine]
    foreign_currency_rows: int  # counted rows in another currency than `currency` (summed as they are)


class MonthlyReview(BaseModel):
    month: str
    from_date: dt.date
    to_date: dt.date
    as_of: dt.date  # the last day looked at: today for the running month, else the month's end
    in_progress: bool  # baselines then cover the same elapsed days
    currency: str
    totals: Totals
    by_category: list[CategoryLine]
    top_merchants: list[MerchantLine]
    unusual: list[UnusualLine]
    budgets: list[BudgetLine]
    subscriptions: Subscriptions
    card_owed: list[CardOwedLine]
    bill_checks: list[BillCheckLine]
    silent_feeds: list[SilentFeedLine]
    data_quality: DataQuality
    notes: list[str]


class Reminder(BaseModel):
    kind: str = "statement_missing"
    account_id: str
    account_name: str
    institution: str | None
    account_kind: str
    expected_through: dt.date  # the last day of the previous month
    reconciled_through: dt.date | None
    due_since: dt.date  # the day this month the reminder started (statement_reminder_day)
    message: str
