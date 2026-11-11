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
    error: str | None
    created_at: datetime
    committed_at: datetime | None

    model_config = {"from_attributes": True}


class BatchDetail(BatchSummary):
    report: StatementReport | None = None


class ReviewItem(BaseModel):
    kind: str  # batch | card_statement | transaction | deleted_transaction | notification | balance_observation | expired_pending | rule | mail_connection
    id: str
    reason: str
    account_id: str | None = None
    occurred_at: datetime | None = None
    difference: MoneyOut | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    actions: list[str] = Field(
        default_factory=list
    )  # restore | swap_match | assign_account | reparse | dismiss | resolve


class ReviewQueue(BaseModel):
    items: list[ReviewItem]
    counts: dict[str, int]


class ConnectorInfo(BaseModel):
    code: str
    label: str
    account_kind: str
    institution: str | None
    needs_mapping: bool
