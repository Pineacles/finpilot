"""`poll_mailbox`: read new bank and card notification mails of one user and ingest them.

Order of work per poll: load the settings, check the schedule (interval and backoff), run the
blocking IMAP fetch in a worker thread, then for each message in ascending UID order:

1. authenticate (configured sender plus the provider's aligned DKIM pass, `app.mail.dkim`); a
   message that fails is counted as rejected with a fixed reason and never parsed;
2. decode it (`app.mail.mime`) and hand it to the live ingest (`ingest.live.ingest_mail`), which
   parses with the connector of the sender and routes, matches and creates pending rows or review
   items exactly like a pushed notification;
3. commit, then move the cursor past the message.

A rejected, oversized or unreadable message is final: it is not retried and does not hold the
cursor back (re-fetching cannot change what its provider already stamped on it). A message that
cannot be stored (database error) stops the batch there; earlier messages stay committed and the
cursor stays in front of the failing one. Message text is never logged: counts and fixed codes only.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import LiveConnector
from app.core import clock
from app.ingest import live
from app.mail import dkim, imap_client, mime
from app.mail.config import MailConfigError, MailSettings, mail_source, mailbox_key
from app.mail.config import load as load_settings
from app.mail.imap_client import CursorState, FetchedMessage, FetchResult, ImapFailure
from app.models.enums import ActorKind, NotificationStatus
from app.models.ledger import MailCursor
from app.models.user import User
from app.services import audit
from app.services.actor import Actor

logger = logging.getLogger(__name__)

BACKOFF_CAP = dt.timedelta(hours=6)
STORAGE = "storage"  # failure code: a message could not be stored

OK, FAILED, SKIPPED = "ok", "failed", "skipped"
REASON_UNCONFIGURED, REASON_OFF, REASON_NOT_DUE, REASON_BACKOFF, REASON_BUSY = (
    "not_configured",
    "off",
    "not_due",
    "backoff",
    "busy",
)
REJECT_TOO_LARGE, REJECT_UNREADABLE = "too_large", "unreadable"

_BUSY: set[str] = set()  # users with a poll in progress in this process: one mailbox at a time


@dataclass(slots=True)
class PollResult:
    state: str  # ok | failed | skipped
    reason: str | None = None  # skipped: why; failed: the fixed error code
    fetched: int = 0
    created: int = 0  # new pending rows
    unparsed: int = 0  # stored for review
    rejected: dict[str, int] = field(default_factory=dict)  # reason code -> count

    @property
    def rejected_total(self) -> int:
        return sum(self.rejected.values())


def backoff_delay(failures: int, poll_minutes: int) -> dt.timedelta:
    """Wait after the n-th consecutive failure: the poll interval doubled each time, capped."""
    base = dt.timedelta(minutes=max(poll_minutes, 1))
    delay: dt.timedelta = base * (2 ** max(failures - 1, 0))
    return min(delay, BACKOFF_CAP)


async def _get_cursor(db: AsyncSession, user_id: str, mailbox: str) -> MailCursor | None:
    return (
        await db.execute(
            select(MailCursor).where(MailCursor.user_id == user_id, MailCursor.mailbox == mailbox)
        )
    ).scalar_one_or_none()


def _not_due(cursor: MailCursor | None, settings: MailSettings, now: dt.datetime) -> str | None:
    if cursor is None:
        return None
    if cursor.next_attempt_at is not None and cursor.next_attempt_at > now:
        return REASON_BACKOFF
    recent = cursor.last_success_at is not None and (
        now - cursor.last_success_at < dt.timedelta(minutes=settings.poll_minutes)
    )
    return REASON_NOT_DUE if cursor.failure_count == 0 and recent else None


async def _record_failure(
    db: AsyncSession, user_id: str, mailbox: str, code: str, now: dt.datetime, poll_minutes: int
) -> None:
    """Count the failure, remember when the streak began and when to try again."""
    cursor = await _get_cursor(db, user_id, mailbox)
    if cursor is None:
        cursor = MailCursor(user_id=user_id, mailbox=mailbox, uidvalidity=0, last_uid=0, failure_count=0)
        db.add(cursor)
    cursor.failure_count = (cursor.failure_count or 0) + 1
    cursor.failing_since = cursor.failing_since or now
    cursor.last_error = code
    cursor.next_attempt_at = now + backoff_delay(cursor.failure_count, poll_minutes)
    await db.commit()
    logger.warning("mail poll failed: %s (%d in a row)", code, cursor.failure_count)


async def _record_failure_cold(
    db: AsyncSession, user_id: str, mailbox: str, code: str, now: dt.datetime, poll_minutes: int
) -> None:
    """`_record_failure` after a rollback (the session may be unusable): best effort."""
    try:
        await db.rollback()
        await _record_failure(db, user_id, mailbox, code, now, poll_minutes)
    except SQLAlchemyError:
        logger.error("mail poll: could not record a failure")


def _connector_for(settings: MailSettings, sender: str) -> LiveConnector | None:
    for connector, senders in settings.connectors:
        if any(sender == s or ("@" not in s and sender.endswith("@" + s)) for s in senders):
            return connector
    return None


def _reject(out: PollResult, uid: int, reason: str) -> None:
    """Count a rejected message; only its UID and a fixed reason are logged."""
    out.rejected[reason] = out.rejected.get(reason, 0) + 1
    logger.info("mail uid %d rejected: %s", uid, reason)


async def _drop_stale(db: AsyncSession, user_id: str, keep: str | None) -> None:
    """Failing cursors of mailboxes or settings the user no longer uses must not linger."""
    stale = (
        (
            await db.execute(
                select(MailCursor).where(
                    MailCursor.user_id == user_id,
                    MailCursor.failure_count > 0,
                    MailCursor.mailbox != (keep or ""),
                )
            )
        )
        .scalars()
        .all()
    )
    for cursor in stale:
        await db.delete(cursor)


async def _ingest_message(
    db: AsyncSession,
    actor: Actor,
    settings: MailSettings,
    message: FetchedMessage,
    now: dt.datetime,
    out: PollResult,
) -> None:
    """Authenticate, decode and ingest one message; counts the outcome in `out`. May raise
    `SQLAlchemyError` when it cannot be stored."""
    if message.raw is None:
        _reject(out, message.uid, message.skipped or REJECT_UNREADABLE)
        return
    try:
        parsed, raw = mime.parse_message(message.raw, now)
    except mime.MailParseError:
        _reject(out, message.uid, REJECT_UNREADABLE)
        return
    failure = dkim.authentication_failure(parsed, settings.senders, settings.authserv)
    connector = _connector_for(settings, raw.sender) if failure is None else None
    source = mail_source(connector) if connector is not None else None
    if failure is not None or source is None:
        _reject(out, message.uid, failure or dkim.REJECT_SENDER)
        return
    result = await live.ingest_mail(db, actor, source, raw)
    if result.created and result.notification.status == NotificationStatus.PENDING_CREATED:
        out.created += 1
    elif result.created and result.notification.status == NotificationStatus.UNPARSED:
        out.unparsed += 1


async def _process(
    db: AsyncSession,
    user: User,
    settings: MailSettings,
    mailbox: str,
    fetched: FetchResult,
    now: dt.datetime,
    out: PollResult,
) -> str | None:
    """Ingest the fetched messages in order, committing and moving the cursor per message.
    Returns a failure code when a message could not be stored (the batch stops there)."""
    cursor = await _get_cursor(db, user.id, mailbox)
    if cursor is None:
        cursor = MailCursor(user_id=user.id, mailbox=mailbox, uidvalidity=fetched.uidvalidity, last_uid=0)
        db.add(cursor)
    if fetched.reset:
        cursor.uidvalidity = fetched.uidvalidity
        cursor.last_uid = 0
    await db.commit()
    actor = Actor(kind=ActorKind.SYSTEM, user_id=user.id)
    for message in fetched.messages:
        try:
            await _ingest_message(db, actor, settings, message, now, out)
            cursor = await _get_cursor(db, user.id, mailbox)
            assert cursor is not None
            cursor.last_uid = max(cursor.last_uid, message.uid)
            await db.commit()
        except SQLAlchemyError:
            await db.rollback()
            return STORAGE
    return None


async def _finish(
    db: AsyncSession,
    user: User,
    mailbox: str,
    fetched: FetchResult,
    now: dt.datetime,
    out: PollResult,
) -> None:
    """Success: clear the failure state and move the cursor to the end of what the server had."""
    cursor = await _get_cursor(db, user.id, mailbox)
    assert cursor is not None
    if not fetched.more and fetched.uidnext > 1:
        cursor.last_uid = max(cursor.last_uid, fetched.uidnext - 1)
    cursor.failure_count = 0
    cursor.failing_since = None
    cursor.next_attempt_at = None
    cursor.last_error = None
    cursor.last_success_at = now
    await _drop_stale(db, user.id, mailbox)
    await audit.record(
        db,
        action="mail.poll",
        actor_kind=ActorKind.SYSTEM,
        user_id=user.id,
        after={
            "fetched": out.fetched,
            "created": out.created,
            "unparsed": out.unparsed,
            "rejected": dict(out.rejected),
        },
    )
    await db.commit()


async def is_due(db: AsyncSession, user_id: str) -> bool:
    """Whether a scheduled tick should poll this user now: configured, not off, interval elapsed and
    not backing off. Cheap (settings and one cursor row); used by the job to skip without a run row."""
    now = clock.utcnow()
    try:
        settings = await load_settings(db, user_id)
    except MailConfigError:
        cursor = await _get_cursor(db, user_id, "config")
        return cursor is None or cursor.next_attempt_at is None or cursor.next_attempt_at <= now
    if settings is None or settings.poll_minutes == 0:
        return False
    cfg = settings.imap
    cursor = await _get_cursor(db, user_id, mailbox_key(cfg.username, cfg.host, cfg.folder))
    return _not_due(cursor, settings, now) is None


async def poll_mailbox(db: AsyncSession, user: User, *, force: bool = False) -> PollResult:
    """Poll the user's mailbox once. `force` ignores the interval and the backoff (manual runs).

    Never raises for mailbox trouble: a failed poll is returned as `state="failed"` with a fixed
    code and recorded on the cursor (visible in the sync status and the review queue).
    """
    if user.id in _BUSY:
        return PollResult(SKIPPED, REASON_BUSY)
    _BUSY.add(user.id)
    try:
        return await _poll(db, user, force)
    finally:
        _BUSY.discard(user.id)


async def _poll(db: AsyncSession, user: User, force: bool) -> PollResult:
    now = clock.utcnow()
    try:
        settings = await load_settings(db, user.id)
    except MailConfigError:
        await _record_failure(db, user.id, "config", imap_client.CONFIG, now, 5)
        return PollResult(FAILED, imap_client.CONFIG)
    if settings is None:
        await _drop_stale(db, user.id, None)
        await db.commit()
        return PollResult(SKIPPED, REASON_UNCONFIGURED)
    if settings.poll_minutes == 0 and not force:
        return PollResult(SKIPPED, REASON_OFF)
    cfg = settings.imap
    mailbox = mailbox_key(cfg.username, cfg.host, cfg.folder)
    cursor = await _get_cursor(db, user.id, mailbox)
    if not force and (reason := _not_due(cursor, settings, now)):
        return PollResult(SKIPPED, reason)
    state = CursorState(cursor.uidvalidity, cursor.last_uid) if cursor and cursor.uidvalidity > 0 else None
    today = clock.today()
    try:
        fetched = await asyncio.to_thread(imap_client.fetch_new, cfg, state, today=today)
    except ImapFailure as failure:
        await _record_failure(db, user.id, mailbox, failure.code, now, settings.poll_minutes)
        return PollResult(FAILED, failure.code)
    except Exception as exc:
        logger.error("mail fetch failed unexpectedly: %s", type(exc).__name__)
        await _record_failure(db, user.id, mailbox, imap_client.UNKNOWN, now, settings.poll_minutes)
        return PollResult(FAILED, imap_client.UNKNOWN)
    out = PollResult(OK, fetched=len(fetched.messages))
    stored = await _process(db, user, settings, mailbox, fetched, now, out)
    failure_code = stored or (fetched.failure.code if fetched.failure else None)
    if failure_code is not None:
        await _record_failure_cold(db, user.id, mailbox, failure_code, now, settings.poll_minutes)
        out.state, out.reason = FAILED, failure_code
        return out
    await _finish(db, user, mailbox, fetched, now, out)
    return out
