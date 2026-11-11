"""Result types of a statement import (what the API shows and `import_batches.report` stores).

Reports hold counts, dates and reasons only. They never carry merchants, descriptions or IBANs:
the same JSON is logged and stored.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.core.money import MoneyOut

# The format names the current UI shows (`ImportResult.format`), by connector code.
LEGACY_FORMAT = {
    "valiant_camt053": "camt053",
    "viseca_csv": "viseca",
    "valiant_csv": "valiant",
    "postfinance_csv": "postfinance",
    "postfinance_pdf": "postfinance_pdf",
    "generic_csv": "mapped_csv",
}


class LogEntry(BaseModel):
    msg: str
    detail: str = ""


class MergeNote(BaseModel):
    """One pending row upgraded in place by a statement line, and why."""

    transaction_id: str
    line_index: int
    score: MoneyOut
    reasons: list[str]
    review_reason: str | None = None


class StatementReport(BaseModel):
    """Outcome for one statement of a file (one `import_batches` row)."""

    part_index: int
    status: str  # committed | failed
    batch_id: str | None = None
    account_id: str | None = None
    statement_id: str | None = None
    period_start: str | None = None
    period_end: str | None = None
    rows_total: int = 0
    rows_inserted: int = 0
    rows_merged: int = 0
    rows_duplicate: int = 0
    rows_failed: int = 0
    categorized: int = 0
    uncategorized: int = 0
    voided: int = 0
    bills_linked: int = 0  # card bills this statement's debits were recognised as (plan B.6)
    bills_mismatched: int = 0  # ... of which do not equal the purchases they should cover
    reconciliation: str = "not_applicable"
    reconciliation_diff: MoneyOut | None = None
    adjustment: MoneyOut | None = None  # a difference the user accepted; the ledger rows are unchanged
    adjustment_reason: str | None = None
    needs_review: bool = False
    review_reasons: list[str] = Field(default_factory=list)
    merges: list[MergeNote] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    log: list[LogEntry] = Field(default_factory=list)


class ImportReport(BaseModel):
    """What `ingest_statement_file` returns."""

    duplicate_file: bool = False
    file_sha256: str = ""
    filename: str = ""
    connector: str = ""
    statements: list[StatementReport] = Field(default_factory=list)
    log: list[LogEntry] = Field(default_factory=list)

    @property
    def format(self) -> str:
        return LEGACY_FORMAT.get(self.connector, self.connector or "unknown")

    def total(self, field: str) -> int:
        return sum(int(getattr(s, field)) for s in self.statements)

    @property
    def failed_statements(self) -> list[StatementReport]:
        return [s for s in self.statements if s.status == "failed"]

    @property
    def inserted_or_merged(self) -> int:
        return self.total("rows_inserted") + self.total("rows_merged")

    def legacy_response(self) -> dict[str, Any]:
        """The keys `/api/import/csv` has always returned, plus the new ones next to them."""
        log = list(self.log)
        for statement in self.statements:
            log.extend(statement.log)
        return {
            "format": self.format,
            "imported": self.inserted_or_merged,
            "skipped": self.total("rows_duplicate"),
            # a failed statement already counts all of its rows as failed (one for an empty one)
            "failed": sum(s.rows_failed or (1 if s.status == "failed" else 0) for s in self.statements),
            "categorized": self.total("categorized"),
            "uncategorized": self.total("uncategorized"),
            "pruned": self.total("voided"),
            "total_rows": self.total("rows_total"),
            "log": [entry.model_dump() for entry in log],
            "settlements": [],
            "duplicate_file": self.duplicate_file,
            "merged": self.total("rows_merged"),
            "needs_review": any(s.needs_review for s in self.statements),
            "batches": [
                {
                    "id": s.batch_id,
                    "status": s.status,
                    "reconciliation": s.reconciliation,
                    "reconciliation_diff": s.reconciliation_diff,
                    "error": s.error,
                }
                for s in self.statements
            ],
        }
