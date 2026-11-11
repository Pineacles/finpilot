"""Pending rows that end: voided by a balanced statement (B.3.7) or by their time to live (B.5).

Nothing here deletes a row. Voided rows stay for audit with a `void_reason`, are hidden by
default, and a very late statement can still revive an expired one (see `matching`).
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import MatchPolicy
from app.core import clock
from app.ingest import batches
from app.models.ledger import NEVER_EXPIRES_SOURCE, Transaction

NOT_IN_STATEMENT = "not_in_statement"
EXPIRED = "expired"
DELETED_BY_USER = "deleted_by_user"
# Who counts as "a person" when deciding whether a row was edited: provenance, never "notes exist".
PERSON_SOURCES = ("user", "agent")


def edited_by_person(row: Transaction) -> bool:
    """A user or an agent set the category or wrote the notes. Notes an automatic source wrote
    (`notes_source = 'system'`, or none) do not count."""
    return row.category_source in PERSON_SOURCES or row.notes_source in PERSON_SOURCES


def void_not_in_statement(row: Transaction) -> None:
    """Put a row in the state statement authority leaves a pending row in: void, with the review
    flag only when a person edited it (so the edit can be restored or moved)."""
    edited = edited_by_person(row)
    row.status = "void"
    row.void_reason = NOT_IN_STATEMENT
    row.pending_expires_at = None
    row.needs_review = edited
    row.review_reason = NOT_IN_STATEMENT if edited else None


async def apply_statement_authority(
    db: AsyncSession,
    *,
    user_id: str,
    account_id: str,
    period_start: dt.date | None,
    period_end: dt.date | None,
    policy: MatchPolicy,
    balanced: bool,
) -> int:
    """B.3.7: a statement that reconciled `balanced` is authoritative for its period. Every pending
    row of the account dated from `period_start` to `period_end - window_before` that no line
    claimed becomes `void / not_in_statement`. Any other statement leaves pending rows alone.
    A row edited by the user or an agent is voided too but also flagged for review (restorable).
    Returns how many rows were voided. Call it after the merge, so matched rows are `booked`."""
    if not balanced or period_start is None or period_end is None:
        return 0
    last = period_end - dt.timedelta(days=policy.window_before_days)
    if last < period_start:
        return 0
    in_period = (
        Transaction.user_id == user_id,
        Transaction.account_id == account_id,
        Transaction.status == "pending",
        Transaction.source != NEVER_EXPIRES_SOURCE,  # the card stand-in credit waits for its payment
        Transaction.date >= period_start,
        Transaction.date <= last,
    )
    # coalesce: a NULL source must read as "not edited", never as NULL in the NOT below
    edited = or_(
        func.coalesce(Transaction.category_source, "").in_(PERSON_SOURCES),
        func.coalesce(Transaction.notes_source, "").in_(PERSON_SOURCES),
    )
    # A row the user or an agent has edited is voided like any other (leaving it pending would
    # count it twice: the statement's own line is inserted too) but is also flagged for review.
    # Void keeps id, notes and category, and the review queue can restore it.
    result = await db.execute(
        update(Transaction)
        .where(*in_period)
        .values(
            status="void",
            void_reason=NOT_IN_STATEMENT,
            pending_expires_at=None,
            needs_review=case((edited, True), else_=False),
            review_reason=case((edited, NOT_IN_STATEMENT), else_=None),
            updated_at=clock.utcnow(),
        )
        .execution_options(synchronize_session="fetch")
    )
    return int(result.rowcount or 0)


async def expire_pending(
    db: AsyncSession, now: dt.datetime | None = None, *, user_id: str | None = None
) -> int:
    """B.5: pending rows past `pending_expires_at` become `void / expired` (for the daily job).

    The accounts involved are locked first (sorted, the order every writer uses), so the update
    cannot interleave with an import merging one of these rows: a row merged in the meantime is
    booked by the time the update looks at it and is left alone."""
    moment = now or clock.utcnow()
    due = (
        Transaction.status == "pending",
        Transaction.source != NEVER_EXPIRES_SOURCE,
        Transaction.pending_expires_at.is_not(None),
        Transaction.pending_expires_at < moment,
    )
    find = select(Transaction.account_id).where(*due).distinct()
    if user_id is not None:
        find = find.where(Transaction.user_id == user_id)
    for account_id in sorted((await db.execute(find)).scalars().all()):
        await batches.lock_account(db, account_id)
    stmt = (
        update(Transaction)
        .where(*due)
        .values(status="void", void_reason=EXPIRED, updated_at=moment)
        .execution_options(synchronize_session="fetch")
    )
    if user_id is not None:
        stmt = stmt.where(Transaction.user_id == user_id)
    result = await db.execute(stmt)
    return int(result.rowcount or 0)
