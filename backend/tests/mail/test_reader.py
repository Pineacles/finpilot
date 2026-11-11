"""The reader against a fake IMAP server and the real database. All mail texts and amounts are synthetic."""

from __future__ import annotations

import asyncio
import datetime as dt
import itertools
import json
import logging
import socket
import time

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.valiant_mail import ValiantMail
from app.core import clock
from app.mail import reader
from app.mail.imap_client import ImapFailure
from app.models.audit import AuditLog
from app.models.ledger import MailCursor, Notification, Transaction
from app.models.user import User
from tests.ingest.test_live import card
from tests.mail.conftest import configure
from tests.mail.fakes import PASSWORD, SENDER, make_mail

pytestmark = pytest.mark.asyncio


async def count(db: AsyncSession, model: type) -> int:
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def cursor_of(db: AsyncSession, user: User) -> MailCursor:
    return (await db.execute(select(MailCursor).where(MailCursor.user_id == user.id))).scalar_one()


async def test_imap_runs_in_thread(db, mail_user, box, monkeypatch):
    box.add(make_mail())
    seen: list[str] = []
    real = asyncio.to_thread

    async def spy(func, *args, **kwargs):
        seen.append(getattr(func, "__name__", ""))
        return await real(func, *args, **kwargs)

    monkeypatch.setattr(reader.asyncio, "to_thread", spy)
    result = await reader.poll_mailbox(db, mail_user)
    assert result.state == "ok" and result.created == 1
    assert seen == ["fetch_new"]


async def test_verified_mail_becomes_a_pending_row(db, mail_user, box):
    box.add(make_mail())
    result = await reader.poll_mailbox(db, mail_user)
    assert (result.state, result.fetched, result.created, result.rejected_total) == ("ok", 1, 1, 0)
    row = (await db.execute(select(Transaction).where(Transaction.user_id == mail_user.id))).scalar_one()
    assert row.status == "pending" and row.source == "valiant_mail" and str(row.amount) == "-30.02"
    note = (await db.execute(select(Notification))).scalar_one()
    assert (
        note.external_id == "<m1@bank.example>" and note.raw_text_enc and "Belastung" not in note.raw_text_enc
    )


async def test_two_senders_two_connectors(db, mail_user, box):
    await card(db, mail_user.id, None)
    await configure(
        db,
        mail_user.id,
        mail_sender_overrides=json.dumps({"valiant_mail": SENDER, "viseca_notification": "cards.example"}),
    )
    box.add(make_mail(message_id="<bank@bank.example>"))
    box.add(
        make_mail(
            sender="alerts@cards.example",
            dkim_domain="cards.example",
            body="Kartenzahlung: CHF 23.50 bei Example Kiosk",
            message_id="<card@cards.example>",
        )
    )
    result = await reader.poll_mailbox(db, mail_user)
    assert result.created == 2
    sources = {n.source for n in (await db.execute(select(Notification))).scalars()}
    assert sources == {"valiant_mail", "viseca_mail"}


async def test_unverified_dkim_skipped_cursor_advances(db, mail_user, box):
    box.add(make_mail(dkim_domain=None, message_id="<forged@bank.example>"))
    result = await reader.poll_mailbox(db, mail_user)
    assert result.state == "ok" and result.created == 0 and result.rejected == {"dkim": 1}
    assert await count(db, Notification) == 0 and await count(db, Transaction) == 0
    assert (await cursor_of(db, mail_user)).last_uid == 1
    box.add(make_mail(message_id="<real@bank.example>"))
    again = await reader.poll_mailbox(db, mail_user, force=True)
    assert again.created == 1 and again.rejected_total == 0  # the forged one is not fetched again
    assert len(box.downloaded) == 2


async def test_forged_from_without_dkim_is_never_parsed(db, mail_user, box, monkeypatch):
    parsed: list[str] = []
    original = ValiantMail.parse_mail
    monkeypatch.setattr(
        ValiantMail, "parse_mail", lambda self, msg: parsed.append("x") or original(self, msg)
    )
    box.add(make_mail(dkim_domain=None))
    result = await reader.poll_mailbox(db, mail_user)
    assert result.rejected == {"dkim": 1} and parsed == []


async def test_dkim_pass_for_a_different_domain_is_rejected(db, mail_user, box):
    box.add(make_mail(dkim_domain="evil.example"))
    result = await reader.poll_mailbox(db, mail_user)
    assert result.rejected == {"dkim": 1} and await count(db, Notification) == 0


async def test_dkim_from_an_untrusted_authserv_is_rejected(db, mail_user, box):
    box.add(make_mail(authserv="evil.example"))
    assert (await reader.poll_mailbox(db, mail_user)).rejected == {"dkim": 1}


async def test_other_sender_is_rejected_even_with_a_valid_signature(db, mail_user, box):
    box.add(make_mail(sender="noreply@other.example", dkim_domain="other.example"))
    assert (await reader.poll_mailbox(db, mail_user)).rejected == {"sender": 1}


async def test_second_from_header_is_rejected(db, mail_user, box):
    box.add(b"From: evil@evil.example\n" + make_mail())
    assert (await reader.poll_mailbox(db, mail_user)).rejected_total == 1
    assert await count(db, Notification) == 0


async def test_unparsed_mail_is_stored_for_review_never_guessed(db, mail_user, box):
    box.add(make_mail(body="Your statement is ready, nothing to see here."))
    result = await reader.poll_mailbox(db, mail_user)
    assert (result.created, result.unparsed) == (0, 1)
    note = (await db.execute(select(Notification))).scalar_one()
    assert note.status == "unparsed" and note.amount is None
    assert await count(db, Transaction) == 0


async def test_html_only_mail_is_parsed_from_text(db, mail_user, box):
    box.add(
        make_mail(
            html="<html><body><p>Belastung von CHF 12.50 auf dem Konto main. Neuer Saldo CHF 100.00.</p></body></html>"
        )
    )
    result = await reader.poll_mailbox(db, mail_user)
    assert result.created == 1
    row = (await db.execute(select(Transaction).where(Transaction.user_id == mail_user.id))).scalar_one()
    assert str(row.amount) == "-12.50"


async def test_messages_are_never_marked_read_or_changed(db, mail_user, box):
    box.add(make_mail())
    await reader.poll_mailbox(db, mail_user)
    names = {c[0] for c in box.commands}
    assert "EXAMINE" in names and "SELECT" not in names
    assert names <= {"LOGIN", "EXAMINE", "UID SEARCH", "UID FETCH", "CLOSE"}


async def test_a_30_mb_message_is_skipped_safely(db, mail_user, box):
    uid = box.add(make_mail(message_id="<big@bank.example>"))
    box.sizes[uid] = 30 * 1024 * 1024
    box.add(make_mail(message_id="<small@bank.example>"))
    result = await reader.poll_mailbox(db, mail_user)
    assert result.state == "ok" and result.rejected == {"too_large": 1} and result.created == 1
    assert uid not in box.downloaded
    assert (await cursor_of(db, mail_user)).last_uid >= 2  # the big one does not block the cursor


async def test_cursor_resumes_after_restart(db, mail_user, box):
    box.add(make_mail(message_id="<a@bank.example>"))
    box.add(make_mail(message_id="<b@bank.example>"))
    await reader.poll_mailbox(db, mail_user)
    cur = await cursor_of(db, mail_user)
    assert (cur.uidvalidity, cur.last_uid) == (7, 2)
    reader._BUSY.clear()  # a fresh process knows nothing but the database
    box.downloaded.clear()
    box.add(make_mail(message_id="<c@bank.example>"))
    result = await reader.poll_mailbox(db, mail_user, force=True)
    assert result.fetched == 1 and box.downloaded == [3]
    assert (await cursor_of(db, mail_user)).last_uid == 3


async def test_uidvalidity_change_rescans_without_duplicates(db, mail_user, box):
    box.add(make_mail(message_id="<a@bank.example>"))
    box.add(make_mail(message_id="<b@bank.example>", body="Gutschrift von CHF 5.00 auf dem Konto main."))
    await reader.poll_mailbox(db, mail_user)
    assert await count(db, Transaction) == 2
    # the server renumbers: same mails, new validity and new uids
    box.uidvalidity = 99
    box.messages = {40: box.messages[1], 41: box.messages[2]}
    result = await reader.poll_mailbox(db, mail_user, force=True)
    assert result.state == "ok" and result.fetched == 2 and result.created == 0
    assert await count(db, Transaction) == 2 and await count(db, Notification) == 2
    cur = await cursor_of(db, mail_user)
    assert (cur.uidvalidity, cur.last_uid) == (99, 41)
    assert await count(db, MailCursor) == 1


async def test_failure_mid_batch_keeps_earlier_messages(db, mail_user, box):
    for n in range(3):
        box.add(make_mail(message_id=f"<m{n}@bank.example>"))
    box.fail_fetch_uid = 3
    result = await reader.poll_mailbox(db, mail_user)
    assert result.state == "failed" and result.reason == "timeout" and result.fetched == 2
    assert await count(db, Notification) == 2
    cur = await cursor_of(db, mail_user)
    assert cur.last_uid == 2 and cur.failure_count == 1
    box.fail_fetch_uid = None
    done = await reader.poll_mailbox(db, mail_user, force=True)
    assert done.state == "ok" and done.fetched == 1 and await count(db, Notification) == 3


async def test_storage_failure_stops_the_batch_in_front_of_the_failing_message(
    db, mail_user, box, monkeypatch
):
    from sqlalchemy.exc import OperationalError

    from app.ingest import live

    for n in range(3):
        box.add(make_mail(message_id=f"<m{n}@bank.example>"))
    original = live.ingest_mail
    calls = {"n": 0}

    async def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OperationalError("insert", {}, Exception("db down"))
        return await original(*args, **kwargs)

    monkeypatch.setattr(live, "ingest_mail", flaky)
    result = await reader.poll_mailbox(db, mail_user)
    assert result.state == "failed" and result.reason == "storage"
    assert await count(db, Notification) == 1
    assert (await cursor_of(db, mail_user)).last_uid == 1


async def test_backoff_grows_and_resets_after_success(db, mail_user, box, monkeypatch):
    now = dt.datetime(2026, 11, 11, 12, 0, tzinfo=dt.UTC)
    monkeypatch.setattr(clock, "utcnow", lambda: now)
    box.connect_error = socket.gaierror("lookup")
    delays = []
    for _ in range(4):
        result = await reader.poll_mailbox(db, mail_user, force=True)
        assert (result.state, result.reason) == ("failed", "dns")
        cur = await cursor_of(db, mail_user)
        delays.append(cur.next_attempt_at - now)
    assert delays == [dt.timedelta(minutes=m) for m in (5, 10, 20, 40)]
    assert cur.failure_count == 4 and cur.failing_since == now and cur.last_error == "dns"
    # not due while backing off
    skipped = await reader.poll_mailbox(db, mail_user)
    assert (skipped.state, skipped.reason) == ("skipped", "backoff")
    box.connect_error = None
    later = now + dt.timedelta(minutes=41)
    monkeypatch.setattr(clock, "utcnow", lambda: later)
    box.add(make_mail())
    ok = await reader.poll_mailbox(db, mail_user)
    assert ok.state == "ok" and ok.created == 1
    cur = await cursor_of(db, mail_user)
    assert (cur.failure_count, cur.failing_since, cur.next_attempt_at, cur.last_error) == (
        0,
        None,
        None,
        None,
    )
    assert cur.last_success_at == later


async def test_backoff_is_capped():
    assert reader.backoff_delay(1, 5) == dt.timedelta(minutes=5)
    assert reader.backoff_delay(30, 5) == reader.BACKOFF_CAP
    assert reader.backoff_delay(1, 0) == dt.timedelta(minutes=1)


async def test_interval_and_off(db, mail_user, box, monkeypatch):
    now = dt.datetime(2026, 11, 11, 12, 0, tzinfo=dt.UTC)
    monkeypatch.setattr(clock, "utcnow", lambda: now)
    assert (await reader.poll_mailbox(db, mail_user)).state == "ok"
    soon = await reader.poll_mailbox(db, mail_user)
    assert (soon.state, soon.reason) == ("skipped", "not_due")
    monkeypatch.setattr(clock, "utcnow", lambda: now + dt.timedelta(minutes=6))
    assert (await reader.poll_mailbox(db, mail_user)).state == "ok"
    await configure(db, mail_user.id, mail_poll_minutes="0")
    off = await reader.poll_mailbox(db, mail_user)
    assert (off.state, off.reason) == ("skipped", "off")
    assert (await reader.poll_mailbox(db, mail_user, force=True)).state == "ok"


async def test_unconfigured_user_is_skipped_without_failure(db, user_id, box):
    user = await db.get(User, user_id)
    result = await reader.poll_mailbox(db, user)
    assert (result.state, result.reason) == ("skipped", "not_configured")
    assert box.commands == [] and await count(db, MailCursor) == 0


async def test_host_without_any_sender_reads_nothing(db, user_id, box):
    await configure(db, user_id, mail_sender_overrides="")
    user = await db.get(User, user_id)
    assert (await reader.poll_mailbox(db, user)).reason == "not_configured"
    assert box.commands == []  # never an unfiltered search


async def test_bad_settings_fail_closed_and_recover(db, mail_user, box):
    await configure(db, mail_user.id, mail_trusted_authserv="", mail_imap_host="imap.other.example")
    from app.services import settings as settings_svc

    await settings_svc.delete_keys(db, mail_user.id, ["mail_trusted_authserv"])
    result = await reader.poll_mailbox(db, mail_user)
    assert (result.state, result.reason) == ("failed", "config") and box.commands == []
    await configure(db, mail_user.id)  # fixed
    box.add(make_mail())
    assert (await reader.poll_mailbox(db, mail_user, force=True)).state == "ok"
    assert await count(db, MailCursor) == 1  # the failing config cursor was dropped


async def test_one_users_timeout_does_not_stop_the_next_user(db, user, box, monkeypatch):
    from app.jobs import mail_poll
    from app.jobs.runner import execute_job
    from tests.ingest.test_live import bank

    first, second = await user(), await user()
    for u in (first, second):
        await bank(db, u.id)
        await configure(db, u.id, mail_username=f"{u.id}@example.test")
    box.add(make_mail())
    real = box.factory()

    def factory(cfg):
        if cfg.username.startswith(first.id):
            raise TimeoutError("connect timed out")
        return real(cfg)

    from app.mail import imap_client

    monkeypatch.setattr(imap_client, "default_client", factory)
    a = await execute_job(db, mail_poll.JOB, first.id, manual=True)
    b = await execute_job(db, mail_poll.JOB, second.id, manual=True)
    assert a.status == "failed" and a.error == "Mail connection failed: timeout"
    assert b.status == "ok" and b.items == 1


async def test_fetch_exception_of_an_unexpected_kind_is_contained(db, mail_user, box, monkeypatch):
    def boom(*a, **k):
        raise ValueError("a message with 30.02 and a password")

    monkeypatch.setattr(reader.imap_client, "fetch_new", boom)
    result = await reader.poll_mailbox(db, mail_user)
    assert (result.state, result.reason) == ("failed", "unknown")


async def test_event_loop_stays_responsive_during_a_slow_imap_call(db, mail_user, box):
    box.add(make_mail())
    box.slow_s = 0.4  # blocking sleeps inside the (threaded) client
    ticks: list[float] = []

    async def heartbeat():
        while True:
            ticks.append(time.monotonic())
            await asyncio.sleep(0.02)

    beat = asyncio.create_task(heartbeat())
    started = time.monotonic()
    await reader.poll_mailbox(db, mail_user)
    beat.cancel()
    elapsed = time.monotonic() - started
    gaps = [b - a for a, b in itertools.pairwise(ticks)]
    assert elapsed > 0.4 and len(ticks) > 10
    assert max(gaps) < 0.2  # the loop was never blocked for the length of an IMAP call


async def test_one_poll_per_user_at_a_time(db, mail_user, box):
    reader._BUSY.add(mail_user.id)
    try:
        result = await reader.poll_mailbox(db, mail_user)
    finally:
        reader._BUSY.discard(mail_user.id)
    assert (result.state, result.reason) == ("skipped", "busy") and box.commands == []


async def test_no_amounts_in_logs(db, mail_user, box, caplog):
    box.add(make_mail(message_id="<a@bank.example>"))
    box.add(make_mail(dkim_domain=None, message_id="<b@bank.example>"))
    box.add(make_mail(message_id="<c@bank.example>", body="Gutschrift von CHF 3'500.00 auf dem Konto zzz."))
    caplog.set_level(logging.DEBUG)
    await reader.poll_mailbox(db, mail_user)
    box.connect_error = socket.gaierror("lookup 30.02")
    await reader.poll_mailbox(db, mail_user, force=True)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "rejected" in text
    for secret in ("30.02", "6'170", "6170", "3'500", "bank.example", "me@example.test", PASSWORD):
        assert secret not in text


async def test_password_never_in_logs_or_audit(db, mail_user, box, caplog):
    box.login_error = True
    caplog.set_level(logging.DEBUG)
    result = await reader.poll_mailbox(db, mail_user)
    assert (result.state, result.reason) == ("failed", "auth")
    cur = await cursor_of(db, mail_user)
    assert cur.last_error == "auth" and PASSWORD not in (cur.last_error or "")
    box.login_error = False
    box.add(make_mail())
    await reader.poll_mailbox(db, mail_user, force=True)
    audit_text = json.dumps(
        [[row.action, row.before, row.after] for row in (await db.execute(select(AuditLog))).scalars()],
        default=str,
    )
    assert PASSWORD not in audit_text and "Belastung" not in audit_text and "30.02" not in audit_text
    assert PASSWORD not in "\n".join(r.getMessage() for r in caplog.records)
    poll_rows = [r for r in (await db.execute(select(AuditLog))).scalars() if r.action == "mail.poll"]
    assert poll_rows and poll_rows[-1].after == {"fetched": 1, "created": 1, "unparsed": 0, "rejected": {}}


async def test_imap_failure_object_has_no_server_text():
    failure = ImapFailure("auth", "login")
    assert str(failure) == "IMAP login failed: auth"
