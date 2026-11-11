"""The review queue: everything an import or a live event could not settle on its own.

- statements that failed, do not add up, or are missing a neighbour (`mismatch`, `gap`),
- card bills that do not equal the purchases they should cover (`card_statement`, plan B.6),
- transactions flagged `needs_review` (ambiguous or changed matches, pending rows a statement
  did not contain),
- notifications that could not be parsed or routed (assign an account, dismiss, or reparse after a
  pattern change: see `app.ingest.live`),
- balances a notification reported that differ from the ledger (something is missing),
- pending rows that expired in the last 14 days (they can still be revived by a late statement).

Reminders and the monthly review come with the agent package.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.errors import Invalid
from app.ingest import apply as apply_module
from app.ingest import settle
from app.models.account import BalanceObservation
from app.models.categorization import CategorizationRule
from app.models.enums import BatchStatus, NotificationStatus, ObservationSource
from app.models.ledger import ImportBatch, MailCursor, Notification, Transaction
from app.schemas.imports import ReviewItem, ReviewQueue
from app.services import card_statements
from app.services.ownership import get_owned

EXPIRED_VISIBLE_DAYS = 14
DELETED_VISIBLE_DAYS = 30
DELETED_BY_USER = "deleted_by_user"
RESTORED_TTL_DAYS = 10  # a restored pending row gets a fresh time to live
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


async def _card_statement_items(db: AsyncSession, user_id: str) -> list[ReviewItem]:
    items = []
    for statement in await card_statements.mismatched_statements(db, user_id):
        view = await card_statements.statement_view(db, user_id, statement)
        items.append(
            ReviewItem(
                kind="card_statement",
                id=statement.id,
                reason="bill_mismatch",
                account_id=statement.card_account_id,
                occurred_at=statement.updated_at,
                difference=statement.difference,
                detail={
                    "bill_date": statement.bill_date.isoformat(),
                    "amount_due": str(statement.amount_due),
                    "items_total": str(statement.items_total) if statement.items_total is not None else None,
                    **view["explanation"],
                },
                actions=["resolve"],
            )
        )
    return items


async def _transaction_items(db: AsyncSession, user_id: str) -> list[ReviewItem]:
    rows = (
        (
            await db.execute(
                select(Transaction)
                .where(Transaction.user_id == user_id, Transaction.needs_review)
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
            actions=_actions(t),
        )
        for t in rows
    ]


def _actions(t: Transaction) -> list[str]:
    actions = []
    if t.status == "void":
        actions.append("restore")
    if t.review_reason == "ambiguous_match" and t.merge_log:
        actions.append("swap_match")
    return actions


async def _deleted_items(db: AsyncSession, user_id: str) -> list[ReviewItem]:
    since = clock.utcnow() - dt.timedelta(days=DELETED_VISIBLE_DAYS)
    rows = (
        (
            await db.execute(
                select(Transaction)
                .where(
                    Transaction.user_id == user_id,
                    Transaction.status == "void",
                    Transaction.void_reason == DELETED_BY_USER,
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
            kind="deleted_transaction",
            id=t.id,
            reason=DELETED_BY_USER,
            account_id=t.account_id,
            occurred_at=t.updated_at,
            detail={"date": t.date.isoformat()},
            actions=["restore"],
        )
        for t in rows
    ]


async def _rule_items(db: AsyncSession, user_id: str) -> list[ReviewItem]:
    rows = (
        (
            await db.execute(
                select(CategorizationRule).where(
                    CategorizationRule.user_id == user_id, CategorizationRule.enabled.is_(False)
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        ReviewItem(
            kind="rule", id=r.id, reason=r.disabled_reason or "disabled", detail={"match_type": r.match_type}
        )
        for r in rows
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
            detail=_notification_detail(n),
            actions=_notification_actions(n),
        )
        for n in rows
    ]


def _notification_detail(n: Notification) -> dict[str, Any]:
    """What the review screen shows of a notification. Unparsed ones carry no fields (the raw text
    is encrypted and never listed)."""
    detail: dict[str, Any] = {"source": n.source, "parser_version": n.parser_version}
    if n.status == NotificationStatus.UNROUTED.value:
        detail.update(
            amount=str(n.amount) if n.amount is not None else None,
            currency=n.currency,
            merchant=n.merchant_raw,
            card_last4=n.card_last4,
            account_label=n.account_label,
        )
    return detail


def _notification_actions(n: Notification) -> list[str]:
    if n.status == NotificationStatus.UNROUTED.value:
        return ["assign_account", "dismiss"]
    return ["reparse", "dismiss"]


async def _observation_items(db: AsyncSession, user_id: str) -> list[ReviewItem]:
    """The latest balance a notification reported per account, when it differs from the ledger."""
    latest = (
        select(BalanceObservation.account_id, func.max(BalanceObservation.observed_at).label("at"))
        .where(
            BalanceObservation.user_id == user_id,
            BalanceObservation.source == ObservationSource.NOTIFICATION.value,
        )
        .group_by(BalanceObservation.account_id)
        .subquery()
    )
    rows = (
        (
            await db.execute(
                select(BalanceObservation)
                .join(
                    latest,
                    (BalanceObservation.account_id == latest.c.account_id)
                    & (BalanceObservation.observed_at == latest.c.at),
                )
                .where(
                    BalanceObservation.user_id == user_id,
                    BalanceObservation.source == ObservationSource.NOTIFICATION.value,
                    BalanceObservation.difference.is_not(None),
                    BalanceObservation.difference != 0,
                )
                .order_by(desc(BalanceObservation.observed_at))
                .limit(MAX_ITEMS)
            )
        )
        .scalars()
        .all()
    )
    return [
        ReviewItem(
            kind="balance_observation",
            id=o.id,
            reason="balance_difference",
            account_id=o.account_id,
            occurred_at=o.observed_at,
            difference=o.difference,
            detail={"reported": str(o.balance), "ledger": str(o.ledger_balance)},
        )
        for o in rows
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


MAIL_FAILING_AFTER = 3  # consecutive failed polls before the connection shows up as a review item


async def _mail_items(db: AsyncSession, user_id: str) -> list[ReviewItem]:
    """The mailbox connection has been failing for a while ("mail connection failing since ...")."""
    rows = (
        (
            await db.execute(
                select(MailCursor).where(
                    MailCursor.user_id == user_id, MailCursor.failure_count >= MAIL_FAILING_AFTER
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        ReviewItem(
            kind="mail_connection",
            id=c.id,
            reason=c.last_error or "failing",
            occurred_at=c.failing_since,
            detail={
                "failures": c.failure_count,
                "next_attempt_at": c.next_attempt_at.isoformat() if c.next_attempt_at else None,
            },
        )
        for c in rows
    ]


async def get_queue(db: AsyncSession, user_id: str) -> ReviewQueue:
    """Open review items of one user, newest first within each kind."""
    items = [
        *await _batch_items(db, user_id),
        *await _card_statement_items(db, user_id),
        *await _transaction_items(db, user_id),
        *await _notification_items(db, user_id),
        *await _observation_items(db, user_id),
        *await _expired_items(db, user_id),
        *await _mail_items(db, user_id),
        *await _deleted_items(db, user_id),
        *await _rule_items(db, user_id),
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
                .where(Transaction.user_id == user_id, Transaction.needs_review)
            )
        ).scalar_one()
    )


async def restore_transaction(db: AsyncSession, user_id: str, transaction_id: str) -> Transaction:
    """Bring a void row back (a pending row a statement did not contain, an expired one, or a row the
    user deleted): booked again if it had a booking date, else pending with a fresh time to live."""
    row = await get_owned(db, Transaction, user_id, transaction_id)
    if row.status != "void":
        raise Invalid("Only a voided transaction can be restored")
    if row.booking_date is not None:
        row.status = "booked"
        row.pending_expires_at = None
    else:
        row.status = "pending"
        row.pending_expires_at = clock.utcnow() + dt.timedelta(days=RESTORED_TTL_DAYS)
    row.void_reason = None
    row.needs_review = False
    row.review_reason = None
    await db.flush()
    await settle.on_restored(db, user_id, row)
    await db.commit()
    return row


def _entry(kind: str, **fields: Any) -> dict[str, Any]:
    return {"at": clock.utcnow().isoformat(), "action": kind, **fields}


async def _partner(db: AsyncSession, user_id: str, a: Transaction, with_id: str | None) -> Transaction:
    """The other row of an ambiguous merge: the one named by the caller, else the first competitor
    recorded in the merge log (a competing pending row, or the row that took the other line)."""
    if not a.merge_log:
        raise Invalid("This transaction was not merged from a statement")
    last = a.merge_log[-1]
    competitors = last.get("match", {}).get("competitors", [])
    if with_id is not None:
        return await get_owned(db, Transaction, user_id, with_id)
    if not competitors:
        raise Invalid("There is no competing match to swap with")
    first = competitors[0]
    if first["pending_id"] != a.id:
        return await get_owned(db, Transaction, user_id, first["pending_id"])
    siblings = (
        (
            await db.execute(
                select(Transaction).where(
                    Transaction.user_id == user_id,
                    Transaction.account_id == a.account_id,
                    Transaction.import_batch_id == a.import_batch_id,
                    Transaction.id != a.id,
                )
            )
        )
        .scalars()
        .all()
    )
    for row in siblings:
        if row.merge_log and row.merge_log[-1].get("match", {}).get("line_index") == first["line_index"]:
            return row
    raise Invalid("The competing match can no longer be found")


async def swap_match(
    db: AsyncSession, user_id: str, transaction_id: str, with_id: str | None = None
) -> tuple[Transaction, Transaction]:
    """B.3.4 review action for `ambiguous_match`: give the statement line to the competing row.

    - The competitor is still pending: it takes this row's line and this row goes back to the
      pending state it had before the merge (split).
    - The competitor took another line of the same statement: the two rows exchange their lines
      (swap).
    Both rows keep their ids, notes and categories; the merge log records what happened. Both
    rows must belong to the caller.
    """
    a = await get_owned(db, Transaction, user_id, transaction_id)
    if not a.merge_log or a.status != "booked":
        raise Invalid("This transaction was not merged from a statement")
    b = await _partner(db, user_id, a, with_id)
    if b.id == a.id or b.account_id != a.account_id:
        raise Invalid("These two transactions cannot be swapped")
    a_last = a.merge_log[-1]
    if b.status in ("pending", "void"):
        await _split(db, a, b, a_last)
    elif b.status == "booked" and b.merge_log and b.merge_log[-1].get("batch_id") == a_last.get("batch_id"):
        await _exchange(db, a, b)
    else:
        raise Invalid("These two transactions were not merged together")
    for row in (a, b):
        row.needs_review = False
        row.review_reason = None
    await db.commit()
    return a, b


async def _split(db: AsyncSession, a: Transaction, b: Transaction, a_last: dict[str, Any]) -> None:
    applied, previous = a_last["applied"], a_last["previous"]
    source, batch_id, confidence = a.source, a.import_batch_id, a.match_confidence
    b_previous = apply_module._snapshot(b)
    apply_module.restore_snapshot(a, previous)  # frees the reference and key the line carried
    a.merge_log = [*a.merge_log, _entry("reverted", transaction_id=b.id)]
    await db.flush()
    apply_module.apply_facts(b, applied)
    b.source, b.import_batch_id, b.match_confidence = source, batch_id, confidence
    b.pending_expires_at = None
    b.void_reason = None
    b.merge_log = [
        *b.merge_log,
        _entry("took_line", transaction_id=a.id, previous=b_previous, applied=applied, batch_id=batch_id),
    ]
    await db.flush()


async def _exchange(db: AsyncSession, a: Transaction, b: Transaction) -> None:
    facts_a, facts_b = a.merge_log[-1]["applied"], b.merge_log[-1]["applied"]
    for row in (a, b):  # unique indexes: release both references before either takes the other's
        row.external_ref = None
        row.dedup_key = None
    await db.flush()
    apply_module.apply_facts(a, facts_b)
    apply_module.apply_facts(b, facts_a)
    batch_id = a.merge_log[-1].get("batch_id")
    a.merge_log = [*a.merge_log, _entry("swapped", transaction_id=b.id, applied=facts_b, batch_id=batch_id)]
    b.merge_log = [*b.merge_log, _entry("swapped", transaction_id=a.id, applied=facts_a, batch_id=batch_id)]
    await db.flush()
