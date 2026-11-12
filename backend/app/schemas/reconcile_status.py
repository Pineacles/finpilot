"""Response of `GET /api/dashboard/accounts/reconcile-status`."""

from datetime import date

from pydantic import BaseModel

from app.core.money import MoneyOut


class StatementCheck(BaseModel):
    """One statement (bank file) or one card bill and what the check says about it."""

    id: str
    source: str  # statement | card_bill
    status: str  # balanced | unverified | gap | mismatch
    period_start: date | None  # a card bill: the first purchase date it covers
    period_end: date | None  # a card bill: the last one (or the bill date)
    statement_total: MoneyOut | None  # the closing balance of a statement, the amount due of a bill
    difference: MoneyOut | None  # what is missing (or extra) in the ledger; null when it adds up
    accepted: bool = False  # the owner accepted a difference; the status counts it as balanced
    reason: str | None = None  # why the owner accepted it
    label: str | None = None  # the file name of a statement


class AccountReconcile(BaseModel):
    account_id: str
    name: str
    kind: str  # bank | card
    currency: str
    status: str  # the worst status among all its statements; unverified without any
    reconciled_through: date | None  # last day proven complete by a chain of balanced statements
    statement_count: int
    statements: list[StatementCheck]  # newest first, at most `limit`
