"""Pending rows that end: voided by a balanced statement (B.3.7) or by their time to live (B.5).

Nothing here deletes a row. Voided rows stay for audit with a `void_reason`, are hidden by
default, and a very late statement can still revive an expired one (see `matching`).
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import func, or_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import MatchPolicy
from app.core import clock
from app.models.ledger import Transaction

NOT_IN_STATEMENT = "not_in_statement"
EXPIRED = "expired"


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
    A row edited by the user or an agent is flagged for review instead of voided. Returns how many
    rows were voided. Call it after the merge, so matched rows are `booked`."""
    if not balanced or period_start is None or period_end is None:
        return 0
    last = period_end - dt.timedelta(days=policy.window_before_days)
    if last < period_start:
        return 0
    in_period = (
        Transaction.user_id == user_id,
        Transaction.account_id == account_id,
        Transaction.status == "pending",
        Transaction.date >= period_start,
        Transaction.date <= last,
    )
    # coalesce: a NULL category source or note must read as "not edited", never as NULL in the NOT below
    edited = or_(
        func.coalesce(Transaction.category_source, "").in_(("user", "agent")),
        func.coalesce(Transaction.notes, "") != "",
    )
    # A row the user or an agent has edited is never removed from the ledger by an import: it is
    # flagged for review instead and keeps counting until someone decides.
    await db.execute(
        update(Transaction)
        .where(*in_period, edited)
        .values(needs_review=True, review_reason=NOT_IN_STATEMENT, updated_at=clock.utcnow())
        .execution_options(synchronize_session="fetch")
    )
    result = await db.execute(
        update(Transaction)
        .where(*in_period, ~edited)
        .values(
            status="void",
            void_reason=NOT_IN_STATEMENT,
            pending_expires_at=None,
            needs_review=False,
            review_reason=None,
            updated_at=clock.utcnow(),
        )
        .execution_options(synchronize_session="fetch")
    )
    return int(result.rowcount or 0)


async def expire_pending(
    db: AsyncSession, now: dt.datetime | None = None, *, user_id: str | None = None
) -> int:
    """B.5: pending rows past `pending_expires_at` become `void / expired` (for the daily job)."""
    moment = now or clock.utcnow()
    stmt = (
        update(Transaction)
        .where(
            Transaction.status == "pending",
            Transaction.pending_expires_at.is_not(None),
            Transaction.pending_expires_at < moment,
        )
        .values(status="void", void_reason=EXPIRED, updated_at=moment)
        .execution_options(synchronize_session="fetch")
    )
    if user_id is not None:
        stmt = stmt.where(Transaction.user_id == user_id)
    result = await db.execute(stmt)
    return int(result.rowcount or 0)
