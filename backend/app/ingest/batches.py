"""Import batch lifecycle and the file-hash idempotency rule (plan C.3 step 1).

An uploaded file is identified by `sha256(file) per user`. One `import_batches` row exists per
statement inside the file, keyed by `(user_id, file_sha256, part_index)`. Locks are Postgres
transaction-level advisory locks: they serialise concurrent imports of the same file and of the
same account, and are released when the request's transaction ends.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import ParsedStatement
from app.core import clock
from app.core.config import settings
from app.core.crypto import encrypt_bytes
from app.ingest.report import ImportReport, StatementReport
from app.models.enums import BatchStatus
from app.models.ledger import ImportBatch

FILENAME_MAX = 255


def raw_token_for(data: bytes) -> bytes | None:
    """The encrypted copy of an uploaded file to keep with every batch of it, or None.

    All parts of a multi-statement file carry the same token (so any single part can be parsed
    again), or none does: raw content is never stored unencrypted, so without a configured key,
    or with `IMPORT_KEEP_RAW=false`, nothing is stored. The retention job clears it later.
    """
    return encrypt_bytes(data) if settings.IMPORT_KEEP_RAW else None


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def advisory_lock(db: AsyncSession, key: str) -> None:
    """Wait for the transaction-level advisory lock named `key` (re-entrant inside one session)."""
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


async def lock_file(db: AsyncSession, user_id: str, file_sha256: str) -> None:
    await advisory_lock(db, f"import-file:{user_id}:{file_sha256}")


async def lock_account(db: AsyncSession, account_id: str) -> None:
    await advisory_lock(db, f"import-account:{account_id}")


async def lock_routing(db: AsyncSession, user_id: str, routing_key: str) -> None:
    """Serialise the find-or-create of an account that is routed by IBAN or card number."""
    await advisory_lock(db, f"import-route:{user_id}:{routing_key}")


@dataclass(frozen=True, slots=True)
class StartResult:
    file_sha256: str
    committed: dict[int, ImportBatch]  # parts already imported, by part_index
    parts_total: int | None  # recorded by an earlier run of this file, if any

    @property
    def is_complete_duplicate(self) -> bool:
        return (
            bool(self.committed) and self.parts_total is not None and len(self.committed) >= self.parts_total
        )


async def start(db: AsyncSession, user_id: str, data: bytes, interpretation: bytes = b"") -> StartResult:
    """Take the file lock and look for an earlier import of the same bytes.

    `interpretation` is anything beyond the bytes that changes what the file means (the column
    mapping of a generic CSV): the same bytes read with another mapping are another import.

    A file whose every statement is committed is a duplicate: nothing happens and the stored
    report is returned. A file with only some parts committed (the others failed) is processed
    again, skipping the parts already imported.
    """
    digest = sha256_hex(data + b"\x00" + interpretation) if interpretation else sha256_hex(data)
    await lock_file(db, user_id, digest)
    rows = (
        (
            await db.execute(
                select(ImportBatch).where(
                    ImportBatch.user_id == user_id,
                    ImportBatch.file_sha256 == digest,
                    ImportBatch.status == BatchStatus.COMMITTED.value,
                )
            )
        )
        .scalars()
        .all()
    )
    parts_total: int | None = None
    for row in rows:
        total = row.report.get("parts_total")
        if isinstance(total, int):
            parts_total = max(parts_total or 0, total)
    return StartResult(digest, {r.part_index: r for r in rows}, parts_total)


def stored_statement(row: ImportBatch) -> StatementReport:
    """The statement report saved with a batch; the live columns win over the saved copy, because
    reconciliation is re-evaluated after later imports."""
    payload = dict(row.report)
    payload.pop("parts_total", None)
    report = StatementReport.model_validate(payload)
    report.batch_id = row.id
    report.status = row.status
    report.reconciliation = row.reconciliation
    report.reconciliation_diff = row.reconciliation_diff
    report.adjustment = row.adjustment_amount
    report.adjustment_reason = row.adjustment_reason
    return report


def stored_report(rows: list[ImportBatch], *, filename: str, file_sha256: str) -> ImportReport:
    """The report of a file that was imported before, rebuilt from its batches."""
    ordered = sorted(rows, key=lambda r: r.part_index)
    return ImportReport(
        duplicate_file=True,
        file_sha256=file_sha256,
        filename=filename,
        connector=ordered[0].connector if ordered else "",
        statements=[stored_statement(r) for r in ordered],
    )


async def _find(db: AsyncSession, user_id: str, file_sha256: str, part_index: int) -> ImportBatch | None:
    return (
        await db.execute(
            select(ImportBatch).where(
                ImportBatch.user_id == user_id,
                ImportBatch.file_sha256 == file_sha256,
                ImportBatch.part_index == part_index,
            )
        )
    ).scalar_one_or_none()


def _fill(
    batch: ImportBatch,
    *,
    account_id: str | None,
    connector: str,
    filename: str,
    size_bytes: int,
    statement: ParsedStatement | None,
) -> None:
    batch.account_id = account_id
    batch.connector = connector
    batch.filename = filename[:FILENAME_MAX]
    batch.size_bytes = size_bytes
    batch.statement_id = statement.statement_id[:64] if statement and statement.statement_id else None
    batch.sequence_no = statement.sequence_no if statement else None
    batch.period_start = statement.period_start if statement else None
    batch.period_end = statement.period_end if statement else None
    batch.opening_balance = statement.opening_balance if statement else None
    batch.closing_balance = statement.closing_balance if statement else None


async def begin_part(
    db: AsyncSession,
    *,
    user_id: str,
    account_id: str | None,
    connector: str,
    filename: str,
    file_sha256: str,
    part_index: int,
    size_bytes: int,
    statement: ParsedStatement,
    raw_token: bytes | None,
) -> ImportBatch:
    """The batch row for one statement, status `received`. A failed row from an earlier run of the
    same file is reused (the file may have been rejected by a parser that has since been fixed)."""
    batch = await _find(db, user_id, file_sha256, part_index)
    if batch is None:
        batch = ImportBatch(
            user_id=user_id,
            file_sha256=file_sha256,
            part_index=part_index,
            size_bytes=size_bytes,
            connector=connector,
            filename=filename[:FILENAME_MAX],
            status=BatchStatus.RECEIVED.value,
        )
        db.add(batch)
    _fill(
        batch,
        account_id=account_id,
        connector=connector,
        filename=filename,
        size_bytes=size_bytes,
        statement=statement,
    )
    batch.status = BatchStatus.RECEIVED.value
    batch.error = None
    batch.reconciliation = "not_applicable"
    batch.reconciliation_diff = None
    batch.raw_enc = raw_token
    await db.flush()
    return batch


async def record_failure(
    db: AsyncSession,
    *,
    user_id: str,
    account_id: str | None,
    connector: str,
    filename: str,
    file_sha256: str,
    part_index: int,
    size_bytes: int,
    statement: ParsedStatement | None,
    report: StatementReport,
    parts_total: int,
    raw_token: bytes | None = None,
) -> ImportBatch:
    """Write the `failed` batch row after the statement's own transaction was rolled back."""
    batch = await _find(db, user_id, file_sha256, part_index)
    if batch is not None and batch.status == BatchStatus.COMMITTED.value:
        return batch  # never overwrite an imported statement with a failure
    if batch is None:
        batch = ImportBatch(
            user_id=user_id,
            file_sha256=file_sha256,
            part_index=part_index,
            size_bytes=size_bytes,
            connector=connector,
            filename=filename[:FILENAME_MAX],
            status=BatchStatus.FAILED.value,
        )
        db.add(batch)
    _fill(
        batch,
        account_id=account_id,
        connector=connector,
        filename=filename,
        size_bytes=size_bytes,
        statement=statement,
    )
    batch.status = BatchStatus.FAILED.value
    batch.raw_enc = raw_token
    batch.error = report.error
    batch.reconciliation = report.reconciliation
    batch.reconciliation_diff = report.reconciliation_diff
    batch.rows_total = report.rows_total
    batch.rows_inserted = 0
    batch.rows_merged = 0
    batch.rows_duplicate = 0
    batch.rows_failed = report.rows_failed
    batch.report = {**report.model_dump(mode="json"), "parts_total": parts_total}
    await db.flush()
    report.batch_id = batch.id
    return batch


async def commit_part(
    db: AsyncSession, batch: ImportBatch, report: StatementReport, parts_total: int
) -> None:
    """Mark the statement's batch committed with its counts and report."""
    batch.status = BatchStatus.COMMITTED.value
    batch.committed_at = clock.utcnow()
    batch.rows_total = report.rows_total
    batch.rows_inserted = report.rows_inserted
    batch.rows_merged = report.rows_merged
    batch.rows_duplicate = report.rows_duplicate
    batch.rows_failed = report.rows_failed
    batch.reconciliation = report.reconciliation
    batch.reconciliation_diff = report.reconciliation_diff
    batch.error = None
    report.status = "committed"
    report.batch_id = batch.id
    await store_report(db, batch, report, parts_total)


async def store_report(
    db: AsyncSession, batch: ImportBatch, report: StatementReport, parts_total: int
) -> None:
    """Save the statement report with the batch (again after the chain refresh settled its status)."""
    batch.report = {**report.model_dump(mode="json"), "parts_total": parts_total}
    await db.flush()


async def committed_batches(db: AsyncSession, account_id: str) -> list[ImportBatch]:
    """Committed batches of an account in statement order (period end, then start, then creation)."""
    return list(
        (
            await db.execute(
                select(ImportBatch)
                .where(
                    ImportBatch.account_id == account_id, ImportBatch.status == BatchStatus.COMMITTED.value
                )
                .order_by(
                    ImportBatch.period_end.asc().nulls_last(),
                    ImportBatch.period_start.asc().nulls_last(),
                    ImportBatch.created_at.asc(),
                    ImportBatch.id.asc(),
                )
            )
        )
        .scalars()
        .all()
    )
