"""Response models of the import, review and connector endpoints."""

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.core.money import MoneyOut
from app.ingest.report import StatementReport


class BatchSummary(BaseModel):
    """One statement of an uploaded file, as listed in the import history."""

    id: str
    account_id: str | None
    connector: str
    filename: str
    part_index: int
    status: str  # received | committed | failed
    statement_id: str | None
    period_start: date | None
    period_end: date | None
    opening_balance: MoneyOut | None
    closing_balance: MoneyOut | None
    rows_total: int
    rows_inserted: int
    rows_merged: int
    rows_duplicate: int
    rows_failed: int
    reconciliation: str  # not_applicable | balanced | mismatch | gap
    reconciliation_diff: MoneyOut | None
    adjustment_amount: MoneyOut | None = None  # a difference the user accepted (review action)
    adjustment_reason: str | None = None
    error: str | None
    created_at: datetime
    committed_at: datetime | None

    model_config = {"from_attributes": True}


class BatchDetail(BatchSummary):
    report: StatementReport | None = None


class ReviewItem(BaseModel):
    """One open item of the review queue (`GET /api/review`, the only endpoint). Every action is a POST
    (under `/api/review`, `resolve` under the card statements API) that checks the item belongs to the caller (404 otherwise).

    kind -> actions:
    - `batch` (statement failed, mismatch, gap): `accept_difference` (mismatch only)
    - `card_statement` (bill that does not match its purchases): `resolve`
    - `transaction` (needs_review): `restore` (void), `move_to_booked` (void, not in statement, edited),
      `swap_match` (ambiguous match), `dismiss` (possible duplicate or ambiguous match)
    - `deleted_transaction` and `expired_pending`: `restore`
    - `notification` (unrouted or unparsed): `assign_account` and `dismiss` (unrouted), `reparse` and
      `dismiss` (unparsed)
    - `balance_observation` (a bank balance the ledger does not reproduce): none
    - `rule` (disabled by repeated regex timeouts): none
    - `mail_connection` (the mail reader has failed several polls in a row): none
    """

    kind: str  # batch | card_statement | transaction | deleted_transaction | notification | balance_observation | expired_pending | rule | mail_connection
    id: str
    reason: str
    account_id: str | None = None
    occurred_at: datetime | None = None
    difference: MoneyOut | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    actions: list[str] = Field(default_factory=list)  # see ReviewItem docstring for every kind and action


class ReviewQueue(BaseModel):
    items: list[ReviewItem]
    counts: dict[str, int]


class ConnectorInfo(BaseModel):
    code: str
    label: str
    account_kind: str
    institution: str | None
    needs_mapping: bool
