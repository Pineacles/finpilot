"""The review queue: everything an import or a live event could not settle on its own.

- statements that failed, do not add up, or are missing a neighbour (`mismatch`, `gap`),
- card bills that do not equal the purchases they should cover (`card_statement`, plan B.6),
- transactions flagged `needs_review` (ambiguous or changed matches, pending rows a statement
  did not contain),
- notifications that could not be parsed or routed (assign an account, dismiss, or reparse after a
  pattern change: see `app.ingest.live`),
- balances a notification reported that differ from the ledger (something is missing),
- pending rows that expired in the last 14 days (they can still be revived by a late statement).

The monthly review and the statement reminders (`review_reports`) are re-exported here.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.errors import Conflict, Invalid, NotFound
from app.ingest import apply as apply_module
from app.ingest import batches, dedup, expire, reconcile, settle
from app.models.account import Account, BalanceObservation
from app.models.categorization import CategorizationRule
from app.models.enums import BatchStatus, NotificationStatus, ObservationSource
from app.models.ledger import ImportBatch, MailCursor, Notification, Transaction
from app.schemas.imports import ReviewItem, ReviewQueue
from app.services import audit, card_statements
from app.services.actor import Actor
from app.services.ownership import get_owned

EXPIRED_VISIBLE_DAYS = 14
DELETED_VISIBLE_DAYS = 30
DELETED_BY_USER = expire.DELETED_BY_USER
POSSIBLE_DUPLICATE = "possible_duplicate"
AMBIGUOUS_MATCH = "ambiguous_match"
DISMISSIBLE = (POSSIBLE_DUPLICATE, AMBIGUOUS_MATCH)
TWIN_WINDOW_DAYS = 7  # a booked row this many days after a pending row's date may be the same payment
RESTORED_TTL_DAYS = 10  # a restored pending row gets a fresh time to live
MAX_ITEMS = 500
KIND_ORDER = (
    "batch",
    "card_statement",
    "transaction",
    "notification",
    "balance_observation",
    "expired_pending",
    "mail_connection",
    "deleted_transaction",
    "rule",
)
ADJUSTMENT_REASON_MAX = 255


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
                .order_by(desc(ImportBatch.created_at), ImportBatch.id)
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
                "adjustment": str(b.adjustment_amount) if b.adjustment_amount is not None else None,
                "adjustment_reason": b.adjustment_reason,
            },
            actions=["accept_difference"] if b.reconciliation == "mismatch" else [],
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
                .order_by(desc(Transaction.date), Transaction.id)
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
        if t.void_reason == expire.NOT_IN_STATEMENT and expire.edited_by_person(t):
            actions.append("move_to_booked")
    if t.review_reason == AMBIGUOUS_MATCH and t.merge_log:
        actions.append("swap_match")
    if t.review_reason in DISMISSIBLE:
        actions.append("dismiss")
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
                .order_by(desc(Transaction.updated_at), Transaction.id)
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
                select(CategorizationRule)
                .where(
                    CategorizationRule.user_id == user_id,
                    CategorizationRule.enabled.is_(False),
                    func.coalesce(CategorizationRule.disabled_reason, "") != "deleted_by_agent",
                )
                .order_by(CategorizationRule.created_at, CategorizationRule.id)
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
                .order_by(desc(Notification.event_at), Notification.id)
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
            reason=n.status_reason or n.status,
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
        return ["assign_account", "reparse", "dismiss"]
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
                .order_by(desc(BalanceObservation.observed_at), BalanceObservation.id)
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
                .order_by(desc(Transaction.updated_at), Transaction.id)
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
                select(MailCursor)
                .where(MailCursor.user_id == user_id, MailCursor.failure_count >= MAIL_FAILING_AFTER)
                .order_by(MailCursor.mailbox, MailCursor.id)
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
    order = {kind: n for n, kind in enumerate(KIND_ORDER)}
    items.sort(key=lambda i: order.get(i.kind, len(order)))  # stable: the order inside a kind is kept
    counts: dict[str, int] = {}
    for item in items:
        counts[item.kind] = counts.get(item.kind, 0) + 1
    return ReviewQueue(items=items, counts=counts)


async def get_queue_page(
    db: AsyncSession, user_id: str, *, kind: str | None, limit: int, offset: int
) -> tuple[list[ReviewItem], dict[str, int], int]:
    """A page of the queue (same order as `get_queue`), the counts per kind, and the total of the
    selected kind (or of all)."""
    queue = await get_queue(db, user_id)
    selected = [i for i in queue.items if kind is None or i.kind == kind]
    return selected[offset : offset + limit], queue.counts, len(selected)


async def get_item(db: AsyncSession, user_id: str, item_id: str) -> ReviewItem:
    """One open item by id (the id of the transaction, notification, statement, bill, rule or mail
    connection it is about: random uuids, so stable and unguessable). Only this user's queue is
    searched, so an unknown id, a resolved item and another user's item all give the same 404."""
    for item in (await get_queue(db, user_id)).items:
        if item.id == item_id:
            return item
    raise NotFound("Review item not found (it may be resolved already)")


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


async def _lock_row(db: AsyncSession, user_id: str, transaction_id: str) -> Transaction:
    """The owned row, read again after its account's advisory lock is held: an import merging the
    same row a moment ago is seen, and cannot interleave with what the caller does next."""
    row = await get_owned(db, Transaction, user_id, transaction_id)
    await reconcile.lock_accounts(db, [row.account_id])
    await db.refresh(row)
    return row


async def find_live_twins(db: AsyncSession, row: Transaction) -> list[Transaction]:
    """Booked rows that may be the same payment as `row` (a void or pending one): same account and
    amount, booked on its booking date (or within `TWIN_WINDOW_DAYS` after its event date when it was
    never booked), and not contradicting texts. Bringing `row` back next to one is a double count."""
    if row.booking_date is not None:
        first = last = row.booking_date
    else:
        first, last = row.date - dt.timedelta(days=1), row.date + dt.timedelta(days=TWIN_WINDOW_DAYS)
    found = (
        (
            await db.execute(
                select(Transaction)
                .where(
                    Transaction.user_id == row.user_id,
                    Transaction.account_id == row.account_id,
                    Transaction.id != row.id,
                    Transaction.status == "booked",
                    Transaction.amount == row.amount,
                    Transaction.booking_date >= first,
                    Transaction.booking_date <= last,
                )
                .order_by(Transaction.created_at, Transaction.id)
            )
        )
        .scalars()
        .all()
    )
    return [t for t in found if dedup.rows_alike(row, t)]


async def restore_transaction(
    db: AsyncSession,
    user_id: str,
    transaction_id: str,
    *,
    confirm_duplicate: bool = False,
    commit: bool = True,
) -> Transaction:
    """Bring a void row back (a pending row a statement did not contain, an expired one, or a row the
    user deleted): booked again if it had a booking date, else pending with a fresh time to live.

    When a live twin exists (a booked row that may be the same payment) the restore is refused with
    a message naming it: restoring would count the payment twice. `confirm_duplicate` restores anyway
    and flags both rows `possible_duplicate`. The account lock is held, and the chain is refreshed."""
    row = await _lock_row(db, user_id, transaction_id)
    if row.status != "void":
        raise Invalid("Only a voided transaction can be restored")
    twins = await find_live_twins(db, row)
    if twins and not confirm_duplicate:
        ids = ", ".join(t.id for t in twins)
        raise Conflict(
            f"A booked transaction for the same payment already exists ({ids}); restoring this one "
            "would count it twice. Restore it only if they are two separate payments."
        )
    if row.booking_date is not None:
        row.status = "booked"
        row.pending_expires_at = None
    else:
        row.status = "pending"
        row.pending_expires_at = clock.utcnow() + dt.timedelta(days=RESTORED_TTL_DAYS)
    row.void_reason = None
    row.needs_review = False
    row.review_reason = None
    for twin in twins:  # only reached with `confirm_duplicate`: flag both sides for a later look
        for flagged in (row, twin):
            flagged.needs_review, flagged.review_reason = True, POSSIBLE_DUPLICATE
    await db.flush()
    await settle.on_restored(db, user_id, row)  # re-link a bill, adopt a payment credit
    await db.flush()
    await reconcile.refresh_accounts(db, user_id, [row.account_id])  # both sides of a settlement pair
    if commit:
        await db.commit()
    return row


async def dismiss_flag(
    db: AsyncSession, actor: Actor, transaction_id: str, *, commit: bool = True
) -> Transaction:
    """Review action: the user looked at a `possible_duplicate` or `ambiguous_match` flag and says it
    is fine. Only the flag goes; the row and its merge log stay. Audited."""
    row = await _lock_row(db, actor.user_id, transaction_id)
    if not row.needs_review or row.review_reason not in DISMISSIBLE:
        raise Invalid("Only a possible duplicate or an ambiguous match can be dismissed")
    before = {"needs_review": True, "review_reason": row.review_reason}
    row.needs_review = False
    row.review_reason = None
    await audit.record_for_actor(
        db,
        actor,
        "review.dismiss",
        entity_type="transaction",
        entity_id=row.id,
        before=before,
        after={"needs_review": False},
    )
    if commit:
        await db.commit()
    return row


async def move_to_booked(
    db: AsyncSession, actor: Actor, transaction_id: str, *, commit: bool = True
) -> tuple[Transaction, Transaction]:
    """Review action for an edited pending row a balanced statement voided (`not_in_statement`): move
    its notes and category onto the booked row of the same payment, when exactly one exists. A
    person's category already on the booked row stays. The voided row keeps its text for audit
    and leaves the review queue. Returns (voided row, booked row). Audited."""
    row = await _lock_row(db, actor.user_id, transaction_id)
    if row.status != "void" or row.void_reason != expire.NOT_IN_STATEMENT:
        raise Invalid("Only a transaction a statement voided can be moved to its booked row")
    if not expire.edited_by_person(row):
        raise Invalid("There are no notes or category of yours to move")
    twins = await find_live_twins(db, row)
    if len(twins) != 1:
        raise Invalid(
            "No booked transaction for this payment was found"
            if not twins
            else "More than one booked transaction could be this payment; restore it or pick one by hand"
        )
    target = twins[0]
    moved: dict[str, Any] = {}
    if row.notes and row.notes_source in expire.PERSON_SOURCES:
        joined = row.notes if not target.notes else f"{target.notes} | {row.notes}"
        target.notes, target.notes_source = joined[:1000], row.notes_source
        moved["notes"] = True
    if (
        row.category_id
        and row.category_source in expire.PERSON_SOURCES
        and target.category_source not in expire.PERSON_SOURCES
    ):
        target.category_id = row.category_id
        target.category_source = row.category_source
        target.category_confidence = row.category_confidence
        moved["category"] = True
    entry = _entry("moved_to_booked", transaction_id=target.id, moved=sorted(moved))
    row.merge_log = [*row.merge_log, entry]
    target.merge_log = [
        *target.merge_log,
        _entry("received_from_void", transaction_id=row.id, moved=sorted(moved)),
    ]
    row.needs_review = False
    row.review_reason = None
    await audit.record_for_actor(
        db,
        actor,
        "review.move_to_booked",
        entity_type="transaction",
        entity_id=row.id,
        after={"target": target.id, "moved": sorted(moved)},
    )
    if commit:
        await db.commit()
    return row, target


async def accept_difference(
    db: AsyncSession, actor: Actor, batch_id: str, reason: str, amount: Decimal | None = None
) -> ImportBatch:
    """Review action for a `mismatch` statement: accept the difference. The amount (and why) is stored
    on the batch and counted into the ledger check of this and every later statement, so the chain
    continues. No ledger row changes. `amount`, when given, must equal the difference as it is now
    (a stale screen must not accept a different number). Audited."""
    batch = await get_owned(db, ImportBatch, actor.user_id, batch_id)
    why = reason.strip()
    if not why or len(why) > ADJUSTMENT_REASON_MAX:
        raise Invalid(f"Give a reason of up to {ADJUSTMENT_REASON_MAX} characters")
    if batch.account_id is None or batch.status != BatchStatus.COMMITTED.value:
        raise Invalid("Only an imported statement can have a difference accepted")
    await reconcile.lock_accounts(db, [batch.account_id])
    await db.refresh(batch)
    account = await db.get(Account, batch.account_id, populate_existing=True)
    if account is None:
        raise Invalid("The account no longer exists")
    await reconcile.refresh_chain(db, account)  # the difference as it is now, under the lock
    diff = batch.reconciliation_diff
    if batch.reconciliation != "mismatch" or diff is None:
        raise Invalid("This statement has no difference to accept")
    if any(
        other.id != batch.id
        and other.reconciliation == "mismatch"
        and other.period_end is not None
        and batch.period_end is not None
        and other.period_end < batch.period_end
        for other in await batches.committed_batches(db, account.id)
    ):
        # later differences include the earlier one: accepting out of order would count it twice
        raise Invalid("Accept the difference of the earlier statement first")
    if amount is not None and amount != diff:
        raise Conflict(f"The difference is now {diff}, not {amount}")
    before = {"adjustment": str(batch.adjustment_amount) if batch.adjustment_amount is not None else None}
    batch.adjustment_amount = (batch.adjustment_amount or Decimal(0)) + diff
    batch.adjustment_reason = why
    batch.adjusted_at = clock.utcnow()
    await db.flush()
    await reconcile.refresh_chain(db, account)
    await audit.record_for_actor(
        db,
        actor,
        "review.accept_difference",
        entity_type="import_batch",
        entity_id=batch.id,
        before=before,
        after={"adjustment": str(batch.adjustment_amount), "reason": why, "accepted": str(diff)},
    )
    await db.commit()
    return batch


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
    db: AsyncSession, user_id: str, transaction_id: str, with_id: str | None = None, *, commit: bool = True
) -> tuple[Transaction, Transaction]:
    """B.3.4 review action for `ambiguous_match`: give the statement line to the competing row.

    - The competitor is still pending: it takes this row's line and this row goes back to the
      pending state it had before the merge (split).
    - The competitor was already voided by a balanced statement: it takes the line and this row
      becomes what statement authority would have made it (void, `not_in_statement`), not a pending
      row nothing will ever settle.
    - The competitor took another line of the same statement: the two rows exchange their lines
      (swap).
    Both rows keep their ids, notes and categories; the merge log records what happened. Both
    rows must belong to the caller. The account lock is held and the chain refreshed afterwards.
    """
    a = await _lock_row(db, user_id, transaction_id)
    if not a.merge_log or a.status != "booked":
        raise Invalid("This transaction was not merged from a statement")
    b = await _partner(db, user_id, a, with_id)
    if b.id == a.id or b.account_id != a.account_id:
        raise Invalid("These two transactions cannot be swapped")
    await db.refresh(b)  # read under the account lock
    a_last = a.merge_log[-1]
    b_voided_by_statement = b.status == "void" and b.void_reason == expire.NOT_IN_STATEMENT
    if b.status in ("pending", "void"):
        await _split(db, a, b, a_last)
    elif b.status == "booked" and b.merge_log and b.merge_log[-1].get("batch_id") == a_last.get("batch_id"):
        await _exchange(db, a, b)
    else:
        raise Invalid("These two transactions were not merged together")
    for row in (a, b):
        row.needs_review = False
        row.review_reason = None
    if b_voided_by_statement:
        expire.void_not_in_statement(a)
        a.merge_log = [*a.merge_log, _entry("voided", reason=expire.NOT_IN_STATEMENT)]
    await db.flush()
    await reconcile.refresh_accounts(db, user_id, [a.account_id])
    if commit:
        await db.commit()
    return a, b


async def _split(db: AsyncSession, a: Transaction, b: Transaction, a_last: dict[str, Any]) -> None:
    applied, previous = a_last["applied"], a_last["previous"]
    source, batch_id, confidence = a.source, a.import_batch_id, a.match_confidence
    linked = await apply_module._linked_notifications(db, b.user_id, [b.id])
    b_previous = apply_module._snapshot(b, linked.get(str(b.id)))
    apply_module.restore_snapshot(a, previous)  # frees the reference and key the line carried
    await apply_module.restore_notification(db, a.user_id, previous)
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
    await apply_module.mark_notifications_matched(db, b.user_id, [b.id])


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


from app.services.review_reports import (
    monthly_review,
    reminder_day,
    statement_reminders,
    valid_reminder_day,
)

__all__ = [
    "accept_difference",
    "count_open",
    "dismiss_flag",
    "find_live_twins",
    "get_queue",
    "get_queue_page",
    "monthly_review",
    "move_to_booked",
    "reminder_day",
    "restore_transaction",
    "statement_reminders",
    "swap_match",
    "valid_reminder_day",
]
