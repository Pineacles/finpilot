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
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors import registry
from app.connectors.base import ColumnMapping, ParsedStatement, ParseError, ParseOptions, StatementConnector
from app.connectors.pdf_sandbox import extract_pages
from app.core import clock
from app.core.config import settings
from app.core.errors import DomainError, Invalid, NotFound, Unprocessable
from app.ingest import apply, batches, card_gaps, categorize_step, dedup, matching, reconcile, routing, settle
from app.ingest.normalize import normalize_lines
from app.ingest.report import ImportReport, LogEntry, StatementReport
from app.models.account import Account
from app.models.ledger import ImportBatch, Transaction
from app.models.user import User
from app.schemas.agent import PreviewStatement, StatementPreview
from app.services import audit, rules
from app.services.actor import Actor
from app.services.ownership import get_owned

logger = logging.getLogger(__name__)

MAX_MERGE_NOTES = 200
POSSIBLE_DUPLICATE = "possible_duplicate"


class StatementRejected(Invalid):
    """The statement is internally inconsistent: nothing is imported from it."""

    def __init__(self, check: reconcile.Check) -> None:
        super().__init__(check.reason or "The statement was rejected")
        self.check = check


class UnsupportedFormat(Invalid):
    """No connector recognises the file."""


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
    bills_linked: int = 0  # filled by `settle.run`
    bills_mismatched: int = 0


AfterApplyHook = Callable[[StatementContext], Awaitable[None]]
AFTER_APPLY: list[AfterApplyHook] = [settle.run]


async def _select_connector(
    filename: str, data: bytes, connector_code: str | None
) -> tuple[StatementConnector, tuple[str, ...] | None]:
    """The connector for a file, and the page texts of a PDF when they were read to choose it.

    A PDF is untrusted and extracting its text takes a while: it runs in the sandboxed child process
    (page, memory and time limits), in a worker thread so the event loop keeps serving. The pages are
    handed on so the parser does not extract them a second time."""
    try:
        if connector_code:
            return registry.get_statement_connector(connector_code, settings), None
    except ParseError as exc:
        raise Invalid(str(exc)) from exc
    pages: tuple[str, ...] | None = None
    if data.startswith(b"%PDF"):
        try:
            pages = tuple(await asyncio.to_thread(extract_pages, data, ParseOptions().max_pdf_pages))
        except ParseError:
            pages = None  # unreadable: the head decides, the parser then reports the problem
    found = registry.sniff_file(filename, data, settings, pages)
    if found is None:
        raise UnsupportedFormat(
            "Unsupported file format. Use Valiant CSV, PostFinance CSV/PDF, Viseca CSV or bill PDF, or camt.053 XML."
        )
    return found, pages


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
    found_id: str | None,
    sr: StatementReport,
    part_index: int,
    parts_total: int,
    file_sha256: str,
    filename: str,
    data: bytes,
    raw_token: bytes | None,
) -> list[str]:
    """The body of one statement's savepoint. Fills `sr`; raises on anything that must roll back.
    Returns the ids of the rows left uncategorized (for the optional AI step after the commit)."""
    if not statement.lines and statement.opening_balance is None:
        raise Invalid("The file contains no transactions")
    internal = reconcile.check_internal(statement)
    if internal.status == "mismatch":
        raise StatementRejected(internal)

    if found_id is not None:
        # The locks were taken up front (`_prepare`); reload so another import's rows are visible.
        found = await db.get(Account, found_id, populate_existing=True)
        if found is None:
            raise Invalid("The account no longer exists")
        account = found
    else:
        # An earlier statement of this file may have created the account since `_prepare` looked.
        existing = await routing.find_account(db, user_id, statement.account, None)
        account = existing or await routing.create_account(
            db, user_id, base_currency, statement.account, connector
        )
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
        raw_token=raw_token,
    )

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
    outcome = await categorize_step.run(db, user_id, applied.inserted, applied.merged)
    flagged_duplicates = await _flag_possible_duplicates(db, user_id, split, applied)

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
    sr.rows_inserted = len(applied.inserted)
    sr.rows_merged = len(applied.merged)
    sr.rows_duplicate = len(split.duplicates)
    sr.categorized = outcome.categorized
    sr.uncategorized = outcome.uncategorized
    sr.merges = applied.notes[:MAX_MERGE_NOTES]
    await batches.commit_part(db, batch, sr, parts_total)
    if account.kind == "card" and settle.uses_bills(account):
        # the bill is a committed anchor now: fill the periods no bill covers before the chain is judged
        await card_gaps.recompute(db, user_id, account)
    # The chain refresh decides the statement's status (and applies statement authority when it is
    # `balanced`), so the report below carries the status AFTER it, not an earlier guess.
    refreshed = await reconcile.refresh_detailed(db, account)
    voided = refreshed.voided.get(batch.id, 0)
    sr.voided = voided
    sr.reconciliation = batch.reconciliation
    sr.reconciliation_diff = batch.reconciliation_diff
    sr.warnings = list(statement.warnings)
    if split.cross_source_matches:
        sr.warnings.append(
            f"{split.cross_source_matches} lines were already imported from another source of this account"
        )
    sr.bills_linked = context.bills_linked
    sr.bills_mismatched = context.bills_mismatched
    reason = _reconciliation_reason(sr.reconciliation)
    if reason:
        sr.review_reasons.append(reason)
    if flagged_duplicates:
        sr.review_reasons.append(
            f"{flagged_duplicates} lines may be the same payment as a row another source imported"
        )
    if context.bills_mismatched:
        sr.review_reasons.append(
            f"{context.bills_mismatched} card bills do not equal the purchases they should cover"
        )
    if applied.flagged:
        sr.review_reasons.append(f"{applied.flagged} merged transactions need a second look")
    sr.needs_review = bool(sr.review_reasons)
    sr.log = _summary_log(sr, outcome, voided)
    await batches.store_report(db, batch, sr, parts_total)
    await reconcile.record_observations(db, account, batch, span)
    # settlement rows are never categorized: they are no spending
    return [
        r.id for r in (*applied.inserted, *applied.merged) if r.category_id is None and r.kind == "regular"
    ]


_RECONCILIATION_REASONS = {"gap": reconcile.GAP_REASON, "mismatch": reconcile.MISMATCH_REASON}


def _reconciliation_reason(status: str) -> str | None:
    return _RECONCILIATION_REASONS.get(status)


async def _flag_possible_duplicates(
    db: AsyncSession, user_id: str, split: dedup.KnownSplit, applied: apply.ApplyResult
) -> int:
    """Flag both sides of an uncertain cross-source repeat: the rows just inserted and the old ones."""
    flagged = 0
    for index in split.suspect_lines:
        row = applied.inserted_by_index.get(index)
        if row is not None and not row.needs_review:
            row.needs_review, row.review_reason = True, POSSIBLE_DUPLICATE
            flagged += 1
    if split.suspect_row_ids:
        await db.execute(
            update(Transaction)
            .where(
                Transaction.user_id == user_id,
                Transaction.id.in_(sorted(split.suspect_row_ids)),
                Transaction.review_reason.is_(None),
            )
            .values(needs_review=True, review_reason=POSSIBLE_DUPLICATE)
            .execution_options(synchronize_session="fetch")
        )
    return flagged


def _new_report(statement: ParsedStatement, part_index: int) -> StatementReport:
    return StatementReport(
        part_index=part_index,
        status="failed",
        statement_id=statement.statement_id,
        period_start=statement.period_start.isoformat() if statement.period_start else None,
        period_end=statement.period_end.isoformat() if statement.period_end else None,
        rows_total=len(statement.lines),
    )


async def _prepare(
    db: AsyncSession, user_id: str, statements: list[ParsedStatement], explicit_id: str | None
) -> dict[int, str | DomainError | None]:
    """Resolve every statement's account and take ALL advisory locks of the file up front.

    Locks come in a fixed order (route keys sorted, then account ids sorted), outside any
    savepoint: two files naming the same accounts in opposite order queue up instead of
    deadlocking, and a lock taken inside a savepoint would be released when it rolls back.
    `None` means "create the account"; a `DomainError` is that statement's failure (for example
    an ambiguous account). A chosen account that contradicts the statement raises `Unprocessable`.
    """
    if explicit_id is None:
        for key in sorted({routing.routing_key(s.account) for s in statements}):
            await batches.lock_routing(db, user_id, key)
    prepared: dict[int, str | DomainError | None] = {}
    for index, statement in enumerate(statements):
        try:
            account = await routing.find_account(db, user_id, statement.account, explicit_id)
        except Invalid as exc:
            prepared[index] = exc
            continue
        if account is not None and explicit_id is not None:
            routing.check_explicit_account(account, statement.account)
        prepared[index] = account.id if account is not None else None
    # The settlement hook writes to the linked card or bank account too: lock those as well.
    await settle.lock_with_linked(db, {v for v in prepared.values() if isinstance(v, str)})
    return prepared


async def _import_statement(
    db: AsyncSession,
    *,
    user_id: str,
    base_currency: str,
    connector: StatementConnector,
    statement: ParsedStatement,
    prepared: str | DomainError | None,
    part_index: int,
    parts_total: int,
    file_sha256: str,
    filename: str,
    data: bytes,
    raw_token: bytes | None,
) -> tuple[StatementReport, list[str]]:
    """One statement in its own savepoint; a failure is reported and recorded, never raised.
    Returns the report and the ids of rows left uncategorized."""
    sr = _new_report(statement, part_index)
    found_id = prepared if isinstance(prepared, str) else None
    try:
        if isinstance(prepared, DomainError):
            raise prepared
        async with db.begin_nested():
            open_ids = await _import_statement_rows(
                db,
                user_id=user_id,
                base_currency=base_currency,
                connector=connector,
                statement=statement,
                found_id=found_id,
                sr=sr,
                part_index=part_index,
                parts_total=parts_total,
                file_sha256=file_sha256,
                filename=filename,
                data=data,
                raw_token=raw_token,
            )
        await rules.persist_disabled(db)
        return sr, open_ids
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
        await rules.persist_disabled(db)  # a rule switched off inside the rolled-back savepoint stays off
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
            raw_token=raw_token,
        )
        return sr, []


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
    connector, pages = await _select_connector(filename, data, connector_code)
    options = ParseOptions(today=clock.today(), currency=base_currency, mapping=mapping, pdf_pages=pages)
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

    if explicit_id is not None and len(statements) > 1:
        raise Unprocessable(
            "An account can only be chosen for a file with a single statement; "
            "import this file without choosing an account"
        )
    raw_token = batches.raw_token_for(data)
    prepared = await _prepare(db, user_id, statements, explicit_id)
    open_ids: list[str] = []
    for part_index, statement in enumerate(statements):
        earlier = started.committed.get(part_index)
        if earlier is not None:
            report.statements.append(batches.stored_statement(earlier))
            continue
        sr, ids = await _import_statement(
            db,
            user_id=user_id,
            base_currency=base_currency,
            connector=connector,
            statement=statement,
            prepared=prepared[part_index],
            part_index=part_index,
            parts_total=len(statements),
            file_sha256=started.file_sha256,
            filename=filename,
            data=data,
            raw_token=raw_token,
        )
        report.statements.append(sr)
        open_ids.extend(ids)

    if report.inserted_or_merged:
        from app.jobs.classifier_train import request_training

        await request_training(db, user_id)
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
    if use_ai and open_ids:
        placed = await categorize_step.run_ai(db, user_id, open_ids)
        if placed:
            report.log.append(LogEntry(msg=f"AI categorization placed {placed} transactions"))
            _credit_ai(report, placed)
    return report


async def _count_flagged(db: AsyncSession, user_id: str, batch_id: str | None) -> int:
    if batch_id is None:
        return 0
    return int(
        (
            await db.execute(
                select(func.count(Transaction.id)).where(
                    Transaction.user_id == user_id,
                    Transaction.import_batch_id == batch_id,
                    Transaction.needs_review.is_(True),
                )
            )
        ).scalar_one()
    )


def _preview_of(sr: StatementReport, *, would_create: bool, flagged: int) -> PreviewStatement:
    return PreviewStatement(
        part_index=sr.part_index,
        ok=sr.error is None,
        error=sr.error,
        account_id=None if would_create else sr.account_id,
        would_create_account=would_create,
        period_start=sr.period_start,
        period_end=sr.period_end,
        rows_total=sr.rows_total,
        would_add=sr.rows_inserted,
        would_merge_into_pending=sr.rows_merged,
        would_skip_duplicate=sr.rows_duplicate,
        would_flag_for_review=flagged,
        would_void_pending=sr.voided,
        reconciliation=sr.reconciliation,
        reconciliation_diff=sr.reconciliation_diff,
        review_reasons=list(sr.review_reasons),
        warnings=list(sr.warnings),
    )


async def _preview_statement(
    db: AsyncSession,
    *,
    index: int,
    statement: ParsedStatement,
    prepared: str | DomainError | None,
    **common: Any,
) -> PreviewStatement:
    """One statement through the real row logic inside a savepoint that stays open for the next one."""
    sr = _new_report(statement, index)
    would_create = prepared is None
    try:
        if isinstance(prepared, DomainError):
            raise prepared
        async with db.begin_nested():
            await _import_statement_rows(
                db,
                statement=statement,
                found_id=prepared if isinstance(prepared, str) else None,
                sr=sr,
                part_index=index,
                raw_token=None,
                **common,
            )
            flagged = await _count_flagged(db, common["user_id"], sr.batch_id)
        return _preview_of(sr, would_create=would_create, flagged=flagged)
    except (ParseError, DomainError, IntegrityError) as exc:
        sr.error = (
            exc.message
            if isinstance(exc, DomainError)
            else str(exc)
            if isinstance(exc, ParseError)
            else "The statement conflicts with stored data"
        )
        if isinstance(exc, StatementRejected):
            sr.reconciliation, sr.reconciliation_diff = exc.check.status, exc.check.diff
            sr.review_reasons.append(exc.message)
        sr.rows_inserted = sr.rows_merged = sr.rows_duplicate = 0
        return _preview_of(sr, would_create=would_create, flagged=0)


async def preview_statement_file(
    db: AsyncSession,
    actor: Actor,
    *,
    data: bytes,
    filename: str,
    account_id: str | None = None,
    connector_code: str | None = None,
    mapping: ColumnMapping | None = None,
) -> StatementPreview:
    """What `ingest_statement_file` would do with this file, without doing it.

    The same parse, routing, dedup, pending-match, categorization and reconciliation code runs, but
    inside one savepoint that is ALWAYS rolled back (also when anything fails), and the steps that
    reach outside the database transaction are left out: no AI, no job request, no audit row, no
    default categories, no rule disable carried over. The database is unchanged afterwards
    (`tests/ingest/test_preview.py` compares every table before and after). Two things differ from a
    real import by design: a file that creates its account is reported with `would_create_account`,
    and categories the user has not created yet are not seeded, so `categorized` counts are not shown.
    """
    user_id = actor.user_id
    explicit = await get_owned(db, Account, user_id, account_id) if account_id else None
    explicit_id = explicit.id if explicit is not None else None
    user = await db.get(User, user_id)
    if user is None:
        raise NotFound("User not found")
    base_currency = explicit.currency if explicit is not None else user.base_currency
    connector, pages = await _select_connector(filename, data, connector_code)
    options = ParseOptions(today=clock.today(), currency=base_currency, mapping=mapping, pdf_pages=pages)
    statements = await _parse(connector, data, options)
    if explicit_id is not None and len(statements) > 1:
        raise Unprocessable(
            "An account can only be chosen for a file with a single statement; "
            "import this file without choosing an account"
        )
    mark = rules.disabled_mark()
    savepoint = await db.begin_nested()
    try:
        started = await batches.start(
            db, user_id, data, mapping.model_dump_json().encode() if mapping else b""
        )
        report = ImportReport(
            file_sha256=started.file_sha256, filename=filename, connector=connector.code, duplicate_file=False
        )
        previews: list[PreviewStatement] = []
        if started.is_complete_duplicate:
            previews = [
                PreviewStatement(
                    part_index=part, ok=True, rows_total=row.rows_total, would_skip_duplicate=row.rows_total,
                    reconciliation=row.reconciliation, period_start=str(row.period_start) if row.period_start else None,
                    period_end=str(row.period_end) if row.period_end else None, account_id=row.account_id,
                )
                for part, row in sorted(started.committed.items())
            ]  # fmt: skip
            return StatementPreview(
                filename=filename, connector=connector.code, format=report.format, duplicate_file=True,
                statements=previews,
            )  # fmt: skip
        prepared = await _prepare(db, user_id, statements, explicit_id)
        for index, statement in enumerate(statements):
            if index in started.committed:
                continue  # imported by an earlier run of this file: a real import skips it too
            previews.append(
                await _preview_statement(
                    db,
                    index=index,
                    statement=statement,
                    prepared=prepared[index],
                    user_id=user_id,
                    base_currency=base_currency,
                    connector=connector,
                    parts_total=len(statements),
                    file_sha256=started.file_sha256,
                    filename=filename,
                    data=data,
                )
            )
        return StatementPreview(
            filename=filename, connector=connector.code, format=report.format, duplicate_file=False,
            statements=previews,
        )  # fmt: skip
    finally:
        await savepoint.rollback()
        rules.disabled_reset(mark)


def _credit_ai(report: ImportReport, placed: int) -> None:
    """Move the AI's placements from `uncategorized` to `categorized` in the returned counts."""
    for statement in report.statements:
        take = min(placed, statement.uncategorized)
        statement.categorized += take
        statement.uncategorized -= take
        placed -= take


__all__ = [
    "AFTER_APPLY",
    "StatementContext",
    "StatementRejected",
    "ingest_statement_file",
    "preview_statement_file",
]
