"""`ingest_live_event`: a bank or card notification becomes a pending ledger row exactly once (plan B.4).

Entry points: `ingest_push` (the phone forwarder), `ingest_mail` (the mail reader) and
`ingest_live_event` (an already parsed `LiveEvent`). Each one:

1. takes an advisory lock for `(user, source, external_id)`, so a retry that overlaps the first
   request waits and then finds it: the same notification twice is a no-op;
2. records the notification in `notifications` (raw text kept encrypted, retention by the raw
   purge job) and settles it:
   - not understood -> `unparsed` (kept for review and `reparse_unparsed`);
   - recognised but not a ledger event (declined payment) -> `ignored`;
   - no unambiguous account -> `unrouted` (`live_routing.route_event`);
   - otherwise, under the account's advisory lock (the same one a statement import holds, so the
     two never interleave): link to an already booked row (`linked_booked`), or to the row another
     channel created for the same purchase (`duplicate`), or create a `pending` row
     (`pending_created`) categorized by the rule chain (no AI step inline).
3. stores a balance reported by the bank as a `balance_observations` row. A balance never changes
   the ledger; a difference to the ledger shows in the review queue.

The request's transaction is committed at the end of each entry point (the commit also releases
the advisory locks).
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors import registry
from app.connectors.base import (
    LiveConnector,
    LiveEvent,
    NotificationIgnored,
    NotSupported,
    PushPayload,
    RawMessage,
)
from app.connectors.viseca_notification import content_id
from app.core import clock
from app.core.crypto import decrypt_value, encrypt_value
from app.core.errors import Invalid
from app.ingest import batches, categorize_step, live_routing, matching, settle
from app.ingest.expire import DELETED_BY_USER
from app.models.account import Account, BalanceObservation
from app.models.enums import NotificationStatus as Status
from app.models.enums import ObservationSource
from app.models.ledger import Notification, Transaction
from app.models.user import User
from app.services import audit
from app.services.accounts import available_balance
from app.services.actor import Actor
from app.services.ownership import get_owned

EXTERNAL_ID_MAX = 255
MERCHANT_MAX = 255
RAW_TEXT_MAX = 20_000  # characters of a mail body kept for review
# Notification states in which a ledger row "belongs" to a notification (a duplicate points at a
# row that already has its own original).
_OWNING = (Status.PENDING_CREATED.value, Status.MATCHED.value, Status.LINKED_BOOKED.value)
LEDGER_STATUSES = frozenset(_OWNING) | {Status.DUPLICATE.value}


@dataclass(frozen=True, slots=True)
class Ignored:
    """The parser recognised the text and it must not touch the ledger."""

    reason: str


Outcome = LiveEvent | Ignored | None


@dataclass(frozen=True, slots=True)
class IngestResult:
    notification: Notification
    created: bool  # False: the same notification was already known (a retry), nothing changed


@dataclass(frozen=True, slots=True)
class ReparseResult:
    checked: int
    resolved: int
    still_unparsed: int
    unreadable: int  # raw text purged or undecryptable


# --------------------------------------------------------------------------- raw text


def _encode_raw(kind: str, **fields: Any) -> str:
    return encrypt_value(json.dumps({"kind": kind, **fields}, ensure_ascii=False))


def _decode_raw(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    plain = decrypt_value(token)
    if not plain:
        return None
    try:
        data = json.loads(plain)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _push_from_raw(source: str, raw: dict[str, Any]) -> PushPayload | None:
    try:
        return PushPayload(
            source=source,
            app=str(raw.get("app", "")),
            title=str(raw.get("title", "")),
            text=str(raw.get("text", "")),
            posted_at=dt.datetime.fromisoformat(raw["posted_at"]),
            event_id=raw.get("event_id"),
        )
    except (KeyError, ValueError):
        return None


def _mail_from_raw(raw: dict[str, Any]) -> RawMessage | None:
    try:
        return RawMessage(
            message_id=str(raw["message_id"]),
            sender=str(raw.get("sender", "")),
            subject=str(raw.get("subject", "")),
            body_text=str(raw.get("body_text", "")),
            received_at=dt.datetime.fromisoformat(raw["received_at"]),
        )
    except (KeyError, ValueError):
        return None


def _parse_push(connector: LiveConnector, payload: PushPayload) -> Outcome:
    try:
        return connector.parse_push(payload)
    except NotificationIgnored as ignored:
        return Ignored(ignored.reason)


def _parse_mail(connector: LiveConnector, msg: RawMessage) -> Outcome:
    try:
        return connector.parse_mail(msg)
    except NotificationIgnored as ignored:
        return Ignored(ignored.reason)


def _parse_stored(connector: LiveConnector, source: str, raw: dict[str, Any]) -> Outcome:
    """Parse the raw text of a stored notification again. None also when the raw is unusable."""
    if raw.get("kind") == "push":
        payload = _push_from_raw(source, raw)
        return _parse_push(connector, payload) if payload is not None else None
    if raw.get("kind") == "mail":
        msg = _mail_from_raw(raw)
        return _parse_mail(connector, msg) if msg is not None else None
    return None


# --------------------------------------------------------------------------- entry points


def _connector_for(source: str) -> LiveConnector:
    connector = registry.live_connector_for_source(source)
    if connector is None:
        raise Invalid("Unknown notification source")
    return connector


def _bounded_id(external_id: str) -> str:
    return external_id if len(external_id) <= EXTERNAL_ID_MAX else content_id("long", external_id)


async def ingest_push(db: AsyncSession, actor: Actor, payload: PushPayload) -> IngestResult:
    """A phone notification: parse with the source's connector, then `_ingest`."""
    connector = _connector_for(payload.source)
    external_id = _bounded_id(
        payload.event_id
        or content_id(payload.source, payload.app, payload.title, payload.text, payload.posted_at.isoformat())
    )
    raw = _encode_raw(
        "push",
        app=payload.app,
        title=payload.title,
        text=payload.text,
        posted_at=payload.posted_at.isoformat(),
        event_id=payload.event_id,
    )
    return await _ingest(
        db,
        actor,
        connector=connector,
        source=payload.source,
        external_id=external_id,
        event_at=payload.posted_at,
        raw=raw,
        parse=lambda: _parse_push(connector, payload),
    )


async def ingest_mail(db: AsyncSession, actor: Actor, source: str, msg: RawMessage) -> IngestResult:
    """A fetched mail (used by the mail reader): parse with the source's connector, then `_ingest`."""
    connector = _connector_for(source)
    raw = _encode_raw(
        "mail",
        message_id=msg.message_id,
        sender=msg.sender,
        subject=msg.subject,
        body_text=msg.body_text[:RAW_TEXT_MAX],
        received_at=msg.received_at.isoformat(),
    )
    return await _ingest(
        db,
        actor,
        connector=connector,
        source=source,
        external_id=_bounded_id(msg.message_id),
        event_at=msg.received_at,
        raw=raw,
        parse=lambda: _parse_mail(connector, msg),
    )


async def ingest_live_event(
    db: AsyncSession, actor: Actor, event: LiveEvent, *, raw_text: str | None = None
) -> Notification:
    """Plan C.3: an already parsed event becomes a notification and, when it is a new payment, a
    pending row. Idempotent per `(user, source, external_id)`."""
    connector = _connector_for(event.source)
    raw = _encode_raw("text", text=raw_text[:RAW_TEXT_MAX]) if raw_text else None
    result = await _ingest(
        db,
        actor,
        connector=connector,
        source=event.source,
        external_id=_bounded_id(event.external_id),
        event_at=event.event_at,
        raw=raw,
        parse=lambda: event,
    )
    return result.notification


async def _lock_event(db: AsyncSession, user_id: str, source: str, external_id: str) -> None:
    await batches.advisory_lock(db, f"live-event:{user_id}:{source}:{external_id}")


async def _find(db: AsyncSession, user_id: str, source: str, external_id: str) -> Notification | None:
    return (
        await db.execute(
            select(Notification).where(
                Notification.user_id == user_id,
                Notification.source == source,
                Notification.external_id == external_id,
            )
        )
    ).scalar_one_or_none()


async def _ingest(
    db: AsyncSession,
    actor: Actor,
    *,
    connector: LiveConnector,
    source: str,
    external_id: str,
    event_at: dt.datetime,
    raw: str | None,
    parse: Callable[[], Outcome],
) -> IngestResult:
    user_id = actor.user_id
    outcome = parse()  # pure; before any write, so NotSupported leaves nothing behind
    await _lock_event(db, user_id, source, external_id)
    known = await _find(db, user_id, source, external_id)
    if known is not None:
        await db.commit()
        return IngestResult(known, created=False)
    note = Notification(
        user_id=user_id,
        source=source,
        external_id=external_id,
        event_at=event_at,
        received_at=clock.utcnow(),
        status=Status.UNPARSED.value,
        parser_version=connector.parser_version,
        raw_text_enc=raw,
    )
    db.add(note)
    await db.flush()
    await _settle(db, user_id, note, connector, outcome)
    if actor.kind.value != "user":
        await audit.record_for_actor(
            db,
            actor,
            "ingest.notification",
            entity_type="notification",
            entity_id=note.id,
            after={"source": source, "status": note.status},
        )
    await db.commit()
    return IngestResult(note, created=True)


# --------------------------------------------------------------------------- settling


def _fill(note: Notification, event: LiveEvent) -> None:
    note.amount = event.amount
    note.currency = event.currency.upper() if event.currency else None
    note.merchant_raw = event.merchant_raw[:MERCHANT_MAX] if event.merchant_raw else None
    note.card_last4 = event.card_last4
    note.account_label = event.account_label[:64] if event.account_label else None
    note.balance_after = event.balance_after


async def _settle(
    db: AsyncSession,
    user_id: str,
    note: Notification,
    connector: LiveConnector,
    outcome: Outcome,
    *,
    account: Account | None = None,
) -> None:
    """Decide what a notification is. `account` forces the account (a review assignment)."""
    note.parser_version = connector.parser_version
    if outcome is None:
        note.status = Status.UNPARSED.value
        return
    if isinstance(outcome, Ignored):
        note.status = Status.IGNORED.value
        return
    event = outcome
    _fill(note, event)
    if event.amount is None or event.amount == 0:
        note.status = Status.IGNORED.value
        return
    if account is None:
        route = await live_routing.route_event(db, user_id, connector, event)
        if route.account is None:
            note.status = Status.UNROUTED.value
            note.account_id = None
            return
        account = route.account
    note.account_id = account.id
    await settle.lock_with_linked(db, [account.id])  # sorted, like every other writer of the ledger
    await _book(db, user_id, account, connector, note, event)


async def _book(
    db: AsyncSession,
    user_id: str,
    account: Account,
    connector: LiveConnector,
    note: Notification,
    event: LiveEvent,
) -> None:
    """B.4 steps 3 to 6 for a routed event. The caller holds the account lock."""
    assert event.amount is not None
    user = await db.get(User, user_id)
    assert user is not None
    amount = event.amount
    currency = account.currency
    local_day = clock.local_date(event.event_at, clock.user_tz(user))
    booked = await _find_booked(db, user_id, account, connector, event, local_day, amount, currency)
    if booked is not None:
        note.transaction_id, note.status = booked.id, Status.LINKED_BOOKED.value
    elif await _find_booked(
        db, user_id, account, connector, event, local_day, amount, currency, deleted=True
    ):
        # The user deleted the booked row of this payment: it is known. Nothing is linked or created
        # (the notification would bring the deleted payment back as a pending row); status `ignored`.
        note.transaction_id, note.status = None, Status.IGNORED.value
    else:
        other = await _find_second_channel(db, user_id, account, event, amount, currency)
        if other is not None:
            note.transaction_id, note.status = other, Status.DUPLICATE.value
        else:
            row = _new_pending(user_id, account, connector, event, local_day, amount, currency)
            db.add(row)
            await db.flush()
            await categorize_step.run(db, user_id, [row])
            note.transaction_id, note.status = row.id, Status.PENDING_CREATED.value
    await db.flush()
    await _observe_balance(db, user_id, account, note, event)


def _new_pending(
    user_id: str,
    account: Account,
    connector: LiveConnector,
    event: LiveEvent,
    local_day: dt.date,
    amount: Decimal,
    currency: str,
) -> Transaction:
    merchant_raw = event.merchant_raw[:MERCHANT_MAX] if event.merchant_raw else None
    return Transaction(
        user_id=user_id,
        account_id=account.id,
        status="pending",
        kind="regular",
        date=local_day,
        amount=amount,
        currency=currency,
        description=merchant_raw or ("Credit notification" if amount > 0 else "Debit notification"),
        merchant_raw=merchant_raw,
        merchant=merchant_raw or "Pending",
        card_last4=event.card_last4,
        source=event.source,
        pending_expires_at=event.event_at + dt.timedelta(days=connector.MATCH_POLICY.pending_ttl_days),
    )


# --------------------------------------------------------------------------- B.4 step 3 and 4


def _booked_or_deleted(deleted: bool) -> tuple[Any, ...]:
    if deleted:
        return (Transaction.status == "void", Transaction.void_reason == DELETED_BY_USER)
    return (Transaction.status == "booked",)


def _row_view(row: Transaction) -> matching.PendingView:
    return matching.PendingView(
        id=UUID(row.id),
        created_at=row.created_at,
        date=row.date,
        amount=row.amount,
        currency=row.currency,
        original_amount=row.original_amount,
        original_currency=row.original_currency,
        merchant_raw=row.merchant_raw,
        card_last4=row.card_last4,
        source=row.source,
        category_source=row.category_source,
        notes=row.notes,
        notes_source=row.notes_source,
        status=row.status,
    )


async def _find_booked(
    db: AsyncSession,
    user_id: str,
    account: Account,
    connector: LiveConnector,
    event: LiveEvent,
    local_day: dt.date,
    amount: Decimal,
    currency: str,
    *,
    deleted: bool = False,
) -> Transaction | None:
    """B.4.3: a booked row of the same payment that no notification owns yet (the statement came
    first). The match policy window is mirrored: for a pending row the line is the later side, here
    the booked row is, so its `window_before` is how far AFTER the event the row may be dated."""
    policy = connector.MATCH_POLICY
    mirrored = policy.model_copy(
        update={
            "window_before_days": policy.window_after_days,
            "window_after_days": policy.window_before_days,
        }
    )
    subject = matching.EventSubject(
        date=local_day,
        amount=amount,
        currency=currency,
        merchant_raw=event.merchant_raw,
        card_last4=event.card_last4,
    )
    window = matching.candidate_date_range([subject], mirrored)
    assert window is not None
    owned = (
        select(Notification.id)
        .where(
            Notification.transaction_id == Transaction.id,
            Notification.user_id == Transaction.user_id,
            Notification.status.in_(_OWNING),
        )
        .exists()
    )
    rows = list(
        (
            await db.execute(
                select(Transaction).where(
                    Transaction.user_id == user_id,
                    Transaction.account_id == account.id,
                    *_booked_or_deleted(deleted),
                    Transaction.kind == "regular",
                    Transaction.date >= window[0],
                    Transaction.date <= window[1],
                    ~owned,
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return None
    assignment = matching.assign([_row_view(r) for r in rows], [subject], mirrored)
    if not assignment.matches:
        return None
    best = assignment.matches[0].pending_id
    return next(r for r in rows if UUID(r.id) == best)


async def _find_second_channel(
    db: AsyncSession,
    user_id: str,
    account: Account,
    event: LiveEvent,
    amount: Decimal,
    currency: str,
) -> str | None:
    """B.4.4: the id of the ledger row another channel created for this purchase, or None.

    Candidates are pending rows of other live sources (judged by `created_at`, as the plan says)
    and the rows of notifications from other sources (judged by the notification's own event time,
    so a row that a statement already booked, or a delayed forwarder, still counts)."""
    window = matching.SECOND_CHANNEL_WINDOW
    sources = registry.live_sources() - {event.source}
    views: list[matching.PendingView] = []
    pending = (
        (
            await db.execute(
                select(Transaction).where(
                    Transaction.user_id == user_id,
                    Transaction.account_id == account.id,
                    Transaction.status == "pending",
                    Transaction.amount == amount,
                    Transaction.source.in_(sources),
                    Transaction.created_at >= event.event_at - window,
                    Transaction.created_at <= event.event_at + window,
                )
            )
        )
        .scalars()
        .all()
    )
    views.extend(_row_view(r) for r in pending)
    linked = (
        await db.execute(
            select(Notification, Transaction)
            .join(
                Transaction,
                and_(
                    Transaction.id == Notification.transaction_id, Transaction.user_id == Notification.user_id
                ),
            )
            .where(
                Notification.user_id == user_id,
                Notification.account_id == account.id,
                Notification.source.in_(sources),
                Notification.status.in_(_OWNING),
                Notification.amount == amount,
                Notification.event_at >= event.event_at - window,
                Notification.event_at <= event.event_at + window,
                Transaction.status != "void",
            )
        )
    ).all()
    for other, row in linked:
        views.append(
            matching.PendingView(
                id=UUID(row.id),
                created_at=other.event_at,
                date=row.date,
                amount=row.amount,
                currency=row.currency,
                merchant_raw=other.merchant_raw,
                source=other.source,
            )
        )
    picked = matching.pick_second_channel(
        views,
        matching.EventView(
            source=event.source,
            event_at=event.event_at,
            amount=amount,
            currency=currency,
            merchant_raw=event.merchant_raw,
        ),
    )
    return str(picked.id) if picked is not None else None


# --------------------------------------------------------------------------- B.4 step 6


async def _observe_balance(
    db: AsyncSession, user_id: str, account: Account, note: Notification, event: LiveEvent
) -> None:
    """Store a reported balance as an observation next to what the ledger says. Never edits the ledger."""
    if event.balance_after is None:
        return
    ledger: Decimal | None = None
    difference: Decimal | None = None
    if account.opening_balance is not None:
        ledger = await available_balance(db, user_id, account)
        difference = event.balance_after - ledger
    db.add(
        BalanceObservation(
            user_id=user_id,
            account_id=account.id,
            observed_at=event.event_at,
            balance=event.balance_after,
            source=ObservationSource.NOTIFICATION.value,
            notification_id=note.id,
            ledger_balance=ledger,
            difference=difference,
        )
    )
    await db.flush()


# --------------------------------------------------------------------------- review actions


def _event_of(note: Notification) -> LiveEvent:
    """The event a stored notification describes (for an assignment in the review queue)."""
    return LiveEvent(
        source=note.source,
        external_id=note.external_id,
        event_at=note.event_at,
        amount=note.amount,
        currency=note.currency,
        merchant_raw=note.merchant_raw,
        card_last4=note.card_last4,
        account_label=note.account_label,
        balance_after=note.balance_after,
    )


async def _owned_notification(db: AsyncSession, user_id: str, notification_id: str) -> Notification:
    return await get_owned(db, Notification, user_id, notification_id)


async def assign_account(
    db: AsyncSession, user_id: str, notification_id: str, account_id: str
) -> Notification:
    """Review action for an `unrouted` notification: the user names the account. Both must belong to
    the caller. The notification is then booked like a routed one (booked row, other channel, or a
    new pending row); an account in another currency is refused (no conversion is guessed)."""
    note = await _owned_notification(db, user_id, notification_id)
    account = await get_owned(db, Account, user_id, account_id)
    await _lock_event(db, user_id, note.source, note.external_id)
    await db.refresh(note)
    if note.status != Status.UNROUTED.value:
        raise Invalid("Only an unrouted notification can be assigned to an account")
    if note.currency and note.currency.upper() != account.currency.upper():
        raise Invalid("The account is in another currency than the notification")
    connector = _connector_for(note.source)
    await _settle(db, user_id, note, connector, _event_of(note), account=account)
    await db.commit()
    return note


async def dismiss(db: AsyncSession, user_id: str, notification_id: str) -> Notification:
    """Review action: nothing to book (not a payment, or not mine). The row stays as `ignored`."""
    note = await _owned_notification(db, user_id, notification_id)
    if note.status not in (Status.UNROUTED.value, Status.UNPARSED.value):
        raise Invalid("Only an unparsed or unrouted notification can be dismissed")
    note.status = Status.IGNORED.value
    await db.commit()
    return note


async def reparse_unparsed(
    db: AsyncSession, user_id: str, notification_ids: Sequence[str] | None = None
) -> ReparseResult:
    """Run the parsers again over stored `unparsed` notifications (after a pattern was added).

    A notification that now parses is settled like a new one (so it creates its pending row once:
    its status is no longer `unparsed`, and a second run skips it). One whose raw text was purged
    or cannot be decrypted is counted as `unreadable` and left alone."""
    stmt = select(Notification.id).where(
        Notification.user_id == user_id, Notification.status == Status.UNPARSED.value
    )
    if notification_ids is not None:
        stmt = stmt.where(Notification.id.in_(list(notification_ids)))
    ids = list((await db.execute(stmt.order_by(Notification.event_at, Notification.id))).scalars().all())
    resolved = unreadable = 0
    for note_id in ids:
        note = await db.get(Notification, note_id, populate_existing=True)
        if note is None:
            continue
        await _lock_event(db, user_id, note.source, note.external_id)
        await db.refresh(note)
        if note.status != Status.UNPARSED.value:
            continue  # settled by a concurrent run
        raw = _decode_raw(note.raw_text_enc)
        connector = registry.live_connector_for_source(note.source)
        if raw is None or connector is None:
            unreadable += 1
            continue
        try:
            outcome = _parse_stored(connector, note.source, raw)
        except NotSupported:
            outcome = None
        if isinstance(outcome, LiveEvent):
            outcome = outcome.model_copy(update={"external_id": note.external_id, "event_at": note.event_at})
        await _settle(db, user_id, note, connector, outcome)
        if note.status != Status.UNPARSED.value:
            resolved += 1
    await db.commit()
    return ReparseResult(
        checked=len(ids),
        resolved=resolved,
        still_unparsed=len(ids) - resolved - unreadable,
        unreadable=unreadable,
    )
