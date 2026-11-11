"""`ingest_statement_file`: an uploaded statement becomes ledger rows exactly once (plan C.3).

Transaction design:

- One request, one database transaction, committed once at the end. Everything for one statement
  runs inside its own savepoint (`begin_nested`), so a bad statement in a multi-statement file
  rolls back only itself and its `failed` batch row is written afterwards; the others stand.
- Two transaction-level advisory locks serialise writers: one per user and file hash (the same file
  uploaded twice at once runs once, the second sees it committed and does nothing) and one per
  account (two imports for one account queue up, so their dedup reads see each other's rows).
  A third, per user and IBAN or card number, serialises the creation of an auto-routed account.
  All are released by the final commit.
- The file hash is the idempotency key: a file whose statements are all committed returns its
  stored report with `duplicate_file = true` and writes nothing.
- No bare `except`: only `ParseError`, `DomainError` and `IntegrityError` are caught, per statement.

Seams for the card settlement package: `AFTER_APPLY` holds hooks run after the lines are written
and categorized, before reconciliation; `settle.run` registers there.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors import registry
from app.connectors.base import ColumnMapping, ParsedStatement, ParseError, ParseOptions, StatementConnector
from app.core import clock
from app.core.config import settings
from app.core.errors import DomainError, Invalid, NotFound
from app.ingest import apply, batches, categorize_step, dedup, expire, matching, reconcile, routing, training
from app.ingest.normalize import normalize_lines
from app.ingest.report import ImportReport, LogEntry, StatementReport
from app.models.account import Account
from app.models.ledger import ImportBatch, Transaction
from app.models.user import User
from app.services import audit
from app.services.actor import Actor
from app.services.ownership import get_owned

logger = logging.getLogger(__name__)

MAX_MERGE_NOTES = 200


class StatementRejected(Invalid):
    """The statement is internally inconsistent: nothing is imported from it."""

    def __init__(self, check: reconcile.Check) -> None:
        super().__init__(check.reason or "The statement was rejected")
        self.check = check


@dataclass(slots=True)
class StatementContext:
    """What a post-apply hook can see of the statement being imported."""

    db: AsyncSession
    user_id: str
    account: Account
    batch: ImportBatch
    statement: ParsedStatement
    connector: StatementConnector
    inserted: list[Transaction] = field(default_factory=list)
    merged: list[Transaction] = field(default_factory=list)


AfterApplyHook = Callable[[StatementContext], Awaitable[None]]
AFTER_APPLY: list[AfterApplyHook] = []


def _select_connector(filename: str, data: bytes, connector_code: str | None) -> StatementConnector:
    try:
        if connector_code:
            return registry.get_statement_connector(connector_code, settings)
    except ParseError as exc:
        raise Invalid(str(exc)) from exc
    found = registry.sniff(filename, data[: registry.SNIFF_BYTES], settings)
    if found is None:
        raise Invalid("Unsupported file format. Use Valiant CSV, PostFinance CSV/PDF, or camt.053 XML.")
    return found


async def _parse(connector: StatementConnector, data: bytes, options: ParseOptions) -> list[ParsedStatement]:
    try:
        return await asyncio.to_thread(connector.parse, data, options)
    except ParseError as exc:
        raise Invalid(str(exc)) from exc


def _check_currencies(account: Account, statement: ParsedStatement) -> None:
    expected = account.currency.upper()
    hinted = (statement.account.currency or "").upper()
    if hinted and hinted != expected:
        raise Invalid(f"The statement is in {hinted} but the account is in {expected}")
    if any(line.currency.strip().upper() != expected for line in statement.lines):
        raise Invalid(f"The statement has lines in a currency other than the account's {expected}")


def _summary_log(
    sr: StatementReport, outcome: categorize_step.CategorizeOutcome, voided: int
) -> list[LogEntry]:
    log = [LogEntry(msg=f"Parsed {sr.rows_total} transactions from the file")]
    if sr.rows_duplicate:
        log.append(LogEntry(msg=f"Skipped {sr.rows_duplicate} duplicate transactions"))
    if sr.rows_merged:
        log.append(LogEntry(msg=f"Merged {sr.rows_merged} pending transactions into booked ones"))
    log.append(LogEntry(msg=f"Imported {sr.rows_inserted + sr.rows_merged} transactions"))
    if voided:
        log.append(
            LogEntry(
                msg=f"Voided {voided} pending transactions that the statement does not contain",
                detail="statement authority",
            )
        )
    for method, count in sorted(outcome.by_method.items(), key=lambda item: -item[1]):
        log.append(
            LogEntry(msg=f"  {method}: {count}", detail="categorized" if method != "unmatched" else "pending")
        )
    log.extend(outcome.log)
    log.append(
        LogEntry(msg=f"Done: {outcome.categorized} categorized, {outcome.uncategorized} uncategorized")
    )
    return log


async def _import_statement_rows(
    db: AsyncSession,
    *,
    user_id: str,
    base_currency: str,
    connector: StatementConnector,
    statement: ParsedStatement,
    found: Account | None,
    sr: StatementReport,
    part_index: int,
    parts_total: int,
    file_sha256: str,
    filename: str,
    data: bytes,
    use_ai: bool,
) -> None:
    """The body of one statement's savepoint. Fills `sr`; raises on anything that must roll back."""
    if not statement.lines and statement.opening_balance is None:
        raise Invalid("The file contains no transactions")
    internal = reconcile.check_internal(statement)
    if internal.status == "mismatch":
        raise StatementRejected(internal)

    account = found or await routing.create_account(db, user_id, base_currency, statement.account, connector)
    await batches.lock_account(db, account.id)
    if found is not None:
        await db.refresh(account)  # the lock was taken after the first read: see the other import's rows
    _check_currencies(account, statement)
    sr.account_id = account.id

    batch = await batches.begin_part(
        db,
        user_id=user_id,
        account_id=account.id,
        connector=connector.code,
        filename=filename,
        file_sha256=file_sha256,
        part_index=part_index,
        size_bytes=len(data),
        statement=statement,
        raw=data,
    )
    await reconcile.anchor_account(db, account, statement)

    lines = normalize_lines(account.id, statement.lines)
    split = await dedup.split_known(db, account, connector.code, lines, statement)
    pending = await matching.match_against_pending(db, user_id, account.id, split.new, connector.MATCH_POLICY)
    applied = await apply.apply(
        db,
        user_id=user_id,
        account_id=account.id,
        source=connector.code,
        batch_id=batch.id,
        lines=split.new,
        matches=pending,
    )
    outcome = await categorize_step.run(db, user_id, applied.inserted, applied.merged, use_ai=use_ai)

    context = StatementContext(
        db, user_id, account, batch, statement, connector, inserted=applied.inserted, merged=applied.merged
    )
    for hook in AFTER_APPLY:
        await hook(context)

    span = reconcile.Span(
        batch.id,
        statement.period_start,
        statement.period_end,
        statement.opening_balance,
        statement.closing_balance,
    )
    check = await reconcile.evaluate(db, account, span)
    voided = await expire.apply_statement_authority(
        db,
        user_id=user_id,
        account_id=account.id,
        period_start=statement.period_start,
        period_end=statement.period_end,
        policy=connector.MATCH_POLICY,
        balanced=check.balanced,
    )

    sr.rows_inserted = len(applied.inserted)
    sr.rows_merged = len(applied.merged)
    sr.rows_duplicate = len(split.duplicates)
    sr.categorized = outcome.categorized
    sr.uncategorized = outcome.uncategorized
    sr.voided = voided
    sr.reconciliation = check.status
    sr.reconciliation_diff = check.diff
    sr.merges = applied.notes[:MAX_MERGE_NOTES]
    sr.warnings = list(statement.warnings)
    if check.status in ("gap", "mismatch") and check.reason:
        sr.review_reasons.append(check.reason)
    if applied.flagged:
        sr.review_reasons.append(f"{applied.flagged} merged transactions need a second look")
    sr.needs_review = bool(sr.review_reasons)
    sr.log = _summary_log(sr, outcome, voided)
    await batches.commit_part(db, batch, sr, parts_total)
    await reconcile.refresh_chain(db, account)
    await reconcile.record_observations(db, account, batch, span)


def _new_report(statement: ParsedStatement, part_index: int) -> StatementReport:
    return StatementReport(
        part_index=part_index,
        status="failed",
        statement_id=statement.statement_id,
        period_start=statement.period_start.isoformat() if statement.period_start else None,
        period_end=statement.period_end.isoformat() if statement.period_end else None,
        rows_total=len(statement.lines),
    )


async def _import_statement(
    db: AsyncSession,
    *,
    user_id: str,
    base_currency: str,
    connector: StatementConnector,
    statement: ParsedStatement,
    explicit_account_id: str | None,
    part_index: int,
    parts_total: int,
    file_sha256: str,
    filename: str,
    data: bytes,
    use_ai: bool,
) -> StatementReport:
    """One statement in its own savepoint; a failure is reported and recorded, never raised."""
    sr = _new_report(statement, part_index)
    found_id: str | None = None
    try:
        if explicit_account_id is None:
            await batches.lock_routing(db, user_id, routing.routing_key(statement.account))
        found = await routing.find_account(db, user_id, statement.account, explicit_account_id)
        found_id = found.id if found is not None else None
        async with db.begin_nested():
            await _import_statement_rows(
                db,
                user_id=user_id,
                base_currency=base_currency,
                connector=connector,
                statement=statement,
                found=found,
                sr=sr,
                part_index=part_index,
                parts_total=parts_total,
                file_sha256=file_sha256,
                filename=filename,
                data=data,
                use_ai=use_ai,
            )
        return sr
    except (ParseError, DomainError, IntegrityError) as exc:
        sr.status = "failed"
        sr.rows_inserted = sr.rows_merged = sr.rows_duplicate = 0
        sr.rows_failed = sr.rows_total
        sr.account_id = found_id
        if isinstance(exc, StatementRejected):
            sr.reconciliation = exc.check.status
            sr.reconciliation_diff = exc.check.diff
            sr.review_reasons.append(exc.message)
            sr.needs_review = True
            sr.error = exc.message
        elif isinstance(exc, IntegrityError):
            logger.warning("statement import hit a database constraint (%s)", type(exc.orig).__name__)
            sr.error = (
                "The statement conflicts with data that is already stored; nothing was imported from it"
            )
        else:
            sr.error = str(exc)
        sr.log = [LogEntry(msg=f"Statement {part_index + 1} was not imported: {sr.error}", detail="error")]
        await batches.record_failure(
            db,
            user_id=user_id,
            account_id=found_id,
            connector=connector.code,
            filename=filename,
            file_sha256=file_sha256,
            part_index=part_index,
            size_bytes=len(data),
            statement=statement,
            report=sr,
            parts_total=parts_total,
        )
        return sr


async def ingest_statement_file(
    db: AsyncSession,
    actor: Actor,
    *,
    data: bytes,
    filename: str,
    account_id: str | None = None,
    connector_code: str | None = None,
    use_ai: bool = False,
    mapping: ColumnMapping | None = None,
) -> ImportReport:
    """Import every statement of an uploaded file. See the module docstring for the design.

    `account_id` (checked to belong to the caller) overrides routing. `mapping` is only for the
    generic CSV connector. Raises `Invalid` when the file cannot be read at all; a statement that
    fails inside a readable file is reported in `ImportReport.statements` instead.
    """
    user_id = actor.user_id
    explicit = await get_owned(db, Account, user_id, account_id) if account_id else None
    explicit_id = explicit.id if explicit is not None else None  # plain values survive a savepoint rollback
    started = await batches.start(db, user_id, data, mapping.model_dump_json().encode() if mapping else b"")
    if started.is_complete_duplicate:
        return batches.stored_report(
            list(started.committed.values()), filename=filename, file_sha256=started.file_sha256
        )

    user = await db.get(User, user_id)
    if user is None:
        raise NotFound("User not found")
    base_currency = explicit.currency if explicit is not None else user.base_currency  # a plain str
    connector = _select_connector(filename, data, connector_code)
    options = ParseOptions(today=clock.today(), currency=base_currency, mapping=mapping)
    report = ImportReport(
        file_sha256=started.file_sha256, filename=filename, connector=connector.code, duplicate_file=False
    )
    report.log.append(LogEntry(msg=f"Detected format: {report.format}"))
    try:
        statements = await _parse(connector, data, options)
    except Invalid as exc:
        failed = StatementReport(part_index=0, status="failed", error=exc.message)
        await batches.record_failure(
            db,
            user_id=user_id,
            account_id=explicit_id,
            connector=connector.code,
            filename=filename,
            file_sha256=started.file_sha256,
            part_index=0,
            size_bytes=len(data),
            statement=None,
            report=failed,
            parts_total=1,
        )
        await db.commit()
        raise

    for part_index, statement in enumerate(statements):
        earlier = started.committed.get(part_index)
        if earlier is not None:
            report.statements.append(batches.stored_statement(earlier))
            continue
        report.statements.append(
            await _import_statement(
                db,
                user_id=user_id,
                base_currency=base_currency,
                connector=connector,
                statement=statement,
                explicit_account_id=explicit_id,
                part_index=part_index,
                parts_total=len(statements),
                file_sha256=started.file_sha256,
                filename=filename,
                data=data,
                use_ai=use_ai,
            )
        )

    if report.inserted_or_merged:
        await training.request_training(db, user_id)
    if actor.kind.value != "user":
        await audit.record_for_actor(
            db,
            actor,
            "import.statement_file",
            entity_type="import_file",
            entity_id=None,
            after={
                "connector": connector.code,
                "statements": len(statements),
                "inserted": report.total("rows_inserted"),
                "merged": report.total("rows_merged"),
                "duplicate": report.total("rows_duplicate"),
                "failed": len(report.failed_statements),
            },
        )
    await db.commit()
    return report


__all__ = ["AFTER_APPLY", "StatementContext", "StatementRejected", "ingest_statement_file"]
