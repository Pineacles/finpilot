"""The `mail_poll` job, the sync endpoints, the settings API and the review queue."""

from __future__ import annotations

import json
import logging

from sqlalchemy import func, select

from app.jobs import mail_poll
from app.jobs.registry import all_jobs
from app.jobs.runner import execute_job
from app.mail import imap_client
from app.models.jobs import JobRun
from app.models.ledger import MailCursor
from app.services import review
from tests.ingest.test_live import bank
from tests.mail.conftest import configure
from tests.mail.fakes import AUTHSERV, PASSWORD, SENDER, make_mail


async def test_job_is_registered_per_user_with_a_timeout():
    job = all_jobs()["mail_poll"]
    assert job.per_user and job.timeout_s > 0 and job.schedule.seconds == 60


async def test_idle_ticks_write_no_job_run(db, mail_user, box):
    box.add(make_mail())
    first = await execute_job(db, mail_poll.JOB, mail_user.id)
    assert first.status == "ok" and first.items == 1
    for _ in range(3):  # not due yet
        assert (await execute_job(db, mail_poll.JOB, mail_user.id)).status == "skipped"
    runs = (
        await db.execute(select(func.count()).select_from(JobRun).where(JobRun.job == "mail_poll"))
    ).scalar_one()
    assert runs == 1  # only the real run is recorded


async def test_unconfigured_and_backing_off_users_write_no_run(db, user_id, box):
    assert (await execute_job(db, mail_poll.JOB, user_id)).status == "skipped"
    assert (await db.execute(select(func.count()).select_from(JobRun))).scalar_one() == 0


async def test_backing_off_user_writes_no_run_until_the_retry_is_due(db, mail_user, box):
    box.connect_error = TimeoutError("x")
    assert (await execute_job(db, mail_poll.JOB, mail_user.id)).status == "failed"
    for _ in range(3):
        assert (await execute_job(db, mail_poll.JOB, mail_user.id)).status == "skipped"
    runs = (
        await db.execute(select(func.count()).select_from(JobRun).where(JobRun.job == "mail_poll"))
    ).scalar_one()
    assert runs == 1


async def test_manual_run_ignores_the_interval(db, mail_user, box):
    await execute_job(db, mail_poll.JOB, mail_user.id)
    box.add(make_mail(message_id="<later@bank.example>"))
    assert (await execute_job(db, mail_poll.JOB, mail_user.id)).status == "skipped"
    manual = await execute_job(db, mail_poll.JOB, mail_user.id, manual=True)
    assert (manual.status, manual.items) == ("ok", 1)


async def test_rejected_mail_is_noted_on_an_ok_run(db, mail_user, box):
    box.add(make_mail(dkim_domain=None))
    outcome = await execute_job(db, mail_poll.JOB, mail_user.id)
    assert (outcome.status, outcome.items, outcome.error) == ("ok", 0, "1 rejected")


async def test_cli_run_job_polls_now(db, user_id, box):
    from app.models.user import User
    from tests.cli.test_cli import EMAIL, make_user, run

    await make_user(db)
    owner = (await db.execute(select(User).where(User.email == EMAIL))).scalar_one()
    await bank(db, owner.id)
    await configure(db, owner.id)
    box.add(make_mail())
    first = await run(db, ["run-job", "mail_poll", "--email", EMAIL])
    assert first.code == 0 and "mail_poll" in first.out and "ok items=1" in first.out
    box.add(make_mail(message_id="<next@bank.example>"))
    again = await run(db, ["run-job", "mail_poll", "--email", EMAIL])  # a manual run ignores the interval
    assert "ok items=1" in again.out


async def test_sync_endpoint_old_response_shape_and_status(auth_client, db, box):
    await bank(db, auth_client.user.id)
    await configure(db, auth_client.user.id)
    box.add(make_mail())
    resp = await auth_client.post("/api/sync/mail")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "new_transactions": 1, "balance": None, "errors": []}
    status = {r["source"]: r for r in (await auth_client.get("/api/sync/status")).json()}["mail"]
    assert status["status"] == "success" and status["records_synced"] == 1
    assert status["last_success_at"] and status["error_class"] is None and status["consecutive_failures"] == 0


async def test_sync_status_shows_error_class_and_backoff(auth_client, db, box):
    await configure(db, auth_client.user.id)
    box.login_error = True
    resp = await auth_client.post("/api/sync/mail")
    assert resp.json()["status"] == "failed" and resp.json()["errors"] == ["Mail connection failed: auth"]
    status = {r["source"]: r for r in (await auth_client.get("/api/sync/status")).json()}["mail"]
    assert status["status"] == "failed" and status["error_class"] == "auth"
    assert status["consecutive_failures"] == 1 and status["failing_since"] and status["backoff_until"]
    assert PASSWORD not in json.dumps(status)


async def test_review_queue_shows_a_failing_connection_after_repeated_failures(db, mail_user, box):
    box.connect_error = TimeoutError("x")
    for _n in range(review.MAIL_FAILING_AFTER):
        assert not [
            i for i in (await review.get_queue(db, mail_user.id)).items if i.kind == "mail_connection"
        ]
        await execute_job(db, mail_poll.JOB, mail_user.id, manual=True)
    queue = await review.get_queue(db, mail_user.id)
    items = [i for i in queue.items if i.kind == "mail_connection"]
    assert len(items) == 1 and queue.counts["mail_connection"] == 1
    assert items[0].reason == "timeout" and items[0].occurred_at is not None
    assert items[0].detail["failures"] == review.MAIL_FAILING_AFTER
    box.connect_error = None
    await execute_job(db, mail_poll.JOB, mail_user.id, manual=True)
    assert not [i for i in (await review.get_queue(db, mail_user.id)).items if i.kind == "mail_connection"]


async def test_connection_test_reports_without_echoing_the_server(auth_client, db, box):
    await configure(db, auth_client.user.id)
    ok = await auth_client.post("/api/sync/mail/test")
    assert ok.status_code == 200 and ok.json()["ok"] is True
    box.login_error = True
    bad = await auth_client.post("/api/sync/mail/test")
    body = bad.json()
    assert body["ok"] is False and body["error_class"] == "auth" and body["stage"] == "login"
    assert PASSWORD not in bad.text and "AUTHENTICATIONFAILED" not in bad.text
    assert "EXAMINE" in {c[0] for c in box.commands}


async def test_connection_test_without_settings(auth_client):
    body = (await auth_client.post("/api/sync/mail/test")).json()
    assert body["ok"] is False and body["error_class"] == "config"


async def test_settings_api_masks_the_password_and_validates(auth_client, db, caplog):
    caplog.set_level(logging.DEBUG)
    put = await auth_client.put(
        "/api/settings",
        json={
            "settings": {
                "mail_imap_host": "imap.example.test",
                "mail_username": "me@example.test",
                "mail_password": PASSWORD,
                "mail_sender_overrides": json.dumps({"valiant_mail": SENDER}),
                "mail_trusted_authserv": AUTHSERV,
            }
        },
    )
    assert put.status_code == 200 and PASSWORD not in put.text
    got = await auth_client.get("/api/settings")
    assert got.json()["settings"]["mail_password"] == "********" and PASSWORD not in got.text
    assert "mail_imap_host" in got.json()["groups"]["mail"]["keys"]
    raw = (
        await db.execute(select(__import__("app.models.settings", fromlist=["UserSetting"]).UserSetting))
    ).scalars()
    assert all(PASSWORD not in s.value for s in raw)
    assert PASSWORD not in "\n".join(r.getMessage() for r in caplog.records)
    assert all("gmail_" not in k for k in got.json()["settings"])


async def test_settings_api_rejects_invalid_mail_settings(auth_client):
    bad = [
        {"mail_imap_port": "abc"},
        {"mail_imap_port": "70000"},
        {"mail_poll_minutes": "-1"},
        {"mail_sender_overrides": "not json"},
        {"mail_sender_overrides": json.dumps({"valiant_mail": 'a@b.ch" OR ALL'})},
        {"mail_sender_overrides": json.dumps({"no_such_connector": "a@b.ch"})},
        {
            "mail_sender_overrides": json.dumps(
                {"valiant_mail": "a.example", "viseca_notification": "a.example"}
            )
        },
        {"mail_trusted_authserv": "bad host"},
        {"mail_folder": 'IN"BOX'},
    ]
    for values in bad:
        resp = await auth_client.put("/api/settings", json={"settings": values})
        assert resp.status_code == 400, values


async def test_old_gmail_settings_keys_are_gone(auth_client):
    resp = await auth_client.put("/api/settings", json={"settings": {"gmail_address": "x@example.test"}})
    assert resp.status_code == 200 and resp.json()["updated"] == []


async def test_review_item_and_status_only_for_the_owner(db, mail_user, user, box):
    other = await user()
    box.connect_error = TimeoutError("x")
    for _ in range(3):
        await execute_job(db, mail_poll.JOB, mail_user.id, manual=True)
    assert not [i for i in (await review.get_queue(db, other.id)).items if i.kind == "mail_connection"]
    assert imap_client.TIMEOUT == "timeout"
    assert (await db.execute(select(func.count()).select_from(MailCursor))).scalar_one() == 1
