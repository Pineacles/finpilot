"""The review queue: everything an import or a live event could not settle on its own.

- statements that failed, do not add up, or are missing a neighbour (`mismatch`, `gap`),
- transactions flagged `needs_review` (ambiguous or changed matches, pending rows a statement
  did not contain),
- notifications that could not be parsed or routed,
- pending rows that expired in the last 14 days (they can still be revived by a late statement).

Reminders and the monthly review come with the agent package.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.models.enums import BatchStatus, NotificationStatus
from app.models.ledger import ImportBatch, Notification, Transaction
from app.schemas.imports import ReviewItem, ReviewQueue

EXPIRED_VISIBLE_DAYS = 14
MAX_ITEMS = 500


def _batch_reason(batch: ImportBatch) -> str:
    if batch.status == BatchStatus.FAILED.value:
        return "statement_rejected" if batch.reconciliation == "mismatch" else "import_failed"
    return {"mismatch": "balance_mismatch", "gap": "statement_gap"}.get(
        batch.reconciliation, batch.reconciliation
    )


async def _batch_items(db: AsyncSession, user_id: str) -> list[ReviewItem]:
    rows = (
        (
            await db.execute(
                select(ImportBatch)
                .where(
                    ImportBatch.user_id == user_id,
                    or_(
                        ImportBatch.status == BatchStatus.FAILED.value,
                        ImportBatch.reconciliation.in_(("mismatch", "gap")),
                    ),
                )
                .order_by(desc(ImportBatch.created_at))
                .limit(MAX_ITEMS)
            )
        )
        .scalars()
        .all()
    )
    return [
        ReviewItem(
            kind="batch",
            id=b.id,
            reason=_batch_reason(b),
            account_id=b.account_id,
            occurred_at=b.created_at,
            difference=b.reconciliation_diff,
            detail={
                "filename": b.filename,
                "status": b.status,
                "period_start": b.period_start.isoformat() if b.period_start else None,
                "period_end": b.period_end.isoformat() if b.period_end else None,
            },
        )
        for b in rows
    ]


async def _transaction_items(db: AsyncSession, user_id: str) -> list[ReviewItem]:
    rows = (
        (
            await db.execute(
                select(Transaction)
                .where(Transaction.user_id == user_id, Transaction.needs_review, Transaction.status != "void")
                .order_by(desc(Transaction.date))
                .limit(MAX_ITEMS)
            )
        )
        .scalars()
        .all()
    )
    return [
        ReviewItem(
            kind="transaction",
            id=t.id,
            reason=t.review_reason or "needs_review",
            account_id=t.account_id,
            occurred_at=t.updated_at,
            detail={"date": t.date.isoformat(), "status": t.status},
        )
        for t in rows
    ]


async def _notification_items(db: AsyncSession, user_id: str) -> list[ReviewItem]:
    rows = (
        (
            await db.execute(
                select(Notification)
                .where(
                    Notification.user_id == user_id,
                    Notification.status.in_(
                        (NotificationStatus.UNROUTED.value, NotificationStatus.UNPARSED.value)
                    ),
                )
                .order_by(desc(Notification.event_at))
                .limit(MAX_ITEMS)
            )
        )
        .scalars()
        .all()
    )
    return [
        ReviewItem(
            kind="notification",
            id=n.id,
            reason=n.status,
            account_id=n.account_id,
            occurred_at=n.event_at,
            detail={"source": n.source},
        )
        for n in rows
    ]


async def _expired_items(db: AsyncSession, user_id: str) -> list[ReviewItem]:
    since = clock.utcnow() - dt.timedelta(days=EXPIRED_VISIBLE_DAYS)
    rows = (
        (
            await db.execute(
                select(Transaction)
                .where(
                    Transaction.user_id == user_id,
                    Transaction.status == "void",
                    Transaction.void_reason == "expired",
                    Transaction.updated_at >= since,
                )
                .order_by(desc(Transaction.updated_at))
                .limit(MAX_ITEMS)
            )
        )
        .scalars()
        .all()
    )
    return [
        ReviewItem(
            kind="expired_pending",
            id=t.id,
            reason="expired",
            account_id=t.account_id,
            occurred_at=t.updated_at,
            detail={"date": t.date.isoformat()},
        )
        for t in rows
    ]


async def get_queue(db: AsyncSession, user_id: str) -> ReviewQueue:
    """Open review items of one user, newest first within each kind."""
    items = [
        *await _batch_items(db, user_id),
        *await _transaction_items(db, user_id),
        *await _notification_items(db, user_id),
        *await _expired_items(db, user_id),
    ]
    counts: dict[str, int] = {}
    for item in items:
        counts[item.kind] = counts.get(item.kind, 0) + 1
    return ReviewQueue(items=items, counts=counts)


async def count_open(db: AsyncSession, user_id: str) -> int:
    """How many transactions currently need a second look (for badges)."""
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(Transaction)
                .where(Transaction.user_id == user_id, Transaction.needs_review, Transaction.status != "void")
            )
        ).scalar_one()
    )
