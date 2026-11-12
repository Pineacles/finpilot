"""Jobs that touch user data: snapshot, quotes, cleanup, purge, training request, backup check."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import func, select

from app.core.config import settings
from app.jobs import backup_check, classifier_train, quotes, raw_purge, session_cleanup, snapshots
from app.jobs.registry import JobContext, all_jobs
from app.jobs.runner import execute_job
from app.models.account import Account
from app.models.ledger import Notification
from app.models.portfolio import PortfolioSnapshot, Quote, StockPosition
from app.models.settings import UserSetting
from app.models.user import UserSession
from app.models.watchlist import WatchlistItem


def _ctx(job: str, user_id: str | None = None, now: dt.datetime | None = None) -> JobContext:
    return JobContext(job=job, user_id=user_id, now=now or dt.datetime.now(dt.UTC))


async def _seed_position(db, user_id: str) -> None:
    acct = Account(user_id=user_id, name="Portfolio", kind="broker", currency="USD")
    db.add(acct)
    await db.flush()
    db.add(
        StockPosition(
            user_id=user_id,
            account_id=acct.id,
            symbol="AAPL",
            name="AAPL",
            quantity=2,
            avg_cost_price=90,
            currency="USD",
        )
    )
    now = dt.datetime.now(dt.UTC)
    db.add(Quote(symbol="AAPL", price=100, currency="USD", as_of=now, fetched_at=now))
    await db.commit()


async def test_daily_snapshot_upserts_one_row_per_day(db, user_id):
    await _seed_position(db, user_id)
    with (
        patch("app.services.portfolio.valuation.get_quotes_batch", return_value={}),
        patch("app.services.portfolio.valuation.get_fx_rate", return_value=1.0),
        patch("app.services.portfolio.valuation.get_history", return_value=[]),
    ):
        first = await execute_job(db, snapshots.JOB, user_id)
        second = await execute_job(db, snapshots.JOB, user_id)
    assert (first.status, first.items) == ("ok", 1) and second.status == "ok"
    count = (await db.execute(select(func.count()).select_from(PortfolioSnapshot))).scalar_one()
    assert count == 1
    snap = (await db.execute(select(PortfolioSnapshot))).scalar_one()
    assert snap.written_by == "job"


async def test_snapshot_job_without_positions_writes_nothing(db, user_id):
    outcome = await execute_job(db, snapshots.JOB, user_id)
    assert (outcome.status, outcome.items) == ("ok", 0)


async def test_quotes_refresh_covers_held_and_watched_not_cash(db, user_id):
    await _seed_position(db, user_id)
    acct = (await db.execute(select(Account))).scalars().first()
    db.add(
        StockPosition(
            user_id=user_id,
            account_id=acct.id,
            symbol="CASH",
            name="Cash",
            quantity=1,
            avg_cost_price=1,
            currency="USD",
        )
    )
    db.add(WatchlistItem(user_id=user_id, symbol="MSFT"))
    await db.commit()
    assert await quotes.symbols_to_refresh(db) == ["AAPL", "MSFT"]

    seen: list[str] = []

    async def fake_batch(symbols, cache_ttl=None, *, db=None):
        seen.extend(symbols)
        return {s: {"quote_fetch_failed": s == "MSFT"} for s in symbols}

    with patch("app.jobs.quotes.get_quotes_batch", fake_batch):
        result = await quotes.run(db, _ctx("quotes_refresh"))
    assert seen == ["AAPL", "MSFT"] and result.items == 1 and result.note


async def test_session_cleanup_deletes_only_expired(db, user):
    u = await user()
    now = dt.datetime.now(dt.UTC)

    def session(token: str, idle: dt.timedelta, absolute: dt.timedelta) -> UserSession:
        return UserSession(
            user_id=u.id,
            token_hash=token * 64,
            state="active",
            token_version=1,
            last_seen_at=now,
            idle_expires_at=now + idle,
            expires_at=now + absolute,
        )

    day = dt.timedelta(days=1)
    db.add_all(
        [
            session("a", day, day),  # live
            session("b", -day, day),  # idle expired
            session("c", day, -day),  # expired
        ]
    )
    await db.flush()
    result = await session_cleanup.run(db, _ctx("session_cleanup", now=now))
    assert result.items == 2
    left = (await db.execute(select(UserSession.token_hash))).scalars().all()
    assert left == ["a" * 64]


async def test_raw_purge_clears_old_text_only(db, user, monkeypatch):
    u = await user()
    now = dt.datetime.now(dt.UTC)
    monkeypatch.setattr(settings, "RAW_PAYLOAD_RETENTION_DAYS", 90)

    def note(ext: str, age_days: int, raw: str | None) -> Notification:
        at = now - dt.timedelta(days=age_days)
        return Notification(
            user_id=u.id,
            source="mail",
            external_id=ext,
            event_at=at,
            received_at=at,
            status="unparsed",
            parser_version=1,
            raw_text_enc=raw,
        )

    db.add_all([note("old", 91, "enc"), note("new", 10, "enc"), note("none", 200, None)])
    await db.flush()
    result = await raw_purge.run(db, _ctx("raw_purge", now=now))
    assert result.items == 1
    rows = {n.external_id: n.raw_text_enc for n in (await db.execute(select(Notification))).scalars()}
    assert rows == {"old": None, "new": "enc", "none": None}


async def test_request_training_is_durable_idempotent_and_consumed(db, user_id):
    await classifier_train.request_training(db, user_id)
    await classifier_train.request_training(db, user_id)
    markers = (
        (await db.execute(select(UserSetting).where(UserSetting.key == classifier_train.REQUEST_KEY)))
        .scalars()
        .all()
    )
    assert len(markers) == 1 and markers[0].is_secret is False

    trained: list[str] = []

    async def fake_train(db_, uid):
        trained.append(uid)
        return {"status": "skipped", "reason": "x"}

    with patch("app.jobs.classifier_train.classifier.train_classifier", fake_train):
        outcome = await execute_job(db, classifier_train.QUEUED, None)
    assert trained == [user_id] and outcome.status == "ok"
    left = (
        await db.execute(
            select(func.count())
            .select_from(UserSetting)
            .where(UserSetting.key == classifier_train.REQUEST_KEY)
        )
    ).scalar_one()
    assert left == 0


async def test_queued_training_failure_is_recorded_without_detail(db, user_id):
    await classifier_train.request_training(db, user_id)

    async def broken(db_, uid):
        raise RuntimeError("CHF 12.50 at Some Shop")

    with patch("app.jobs.classifier_train.classifier.train_classifier", broken):
        outcome = await execute_job(db, classifier_train.QUEUED, None)
    assert outcome.status == "failed" and outcome.error is not None
    assert "12" not in outcome.error and "Shop" not in outcome.error


async def test_backup_check_states(tmp_path, monkeypatch):
    now = dt.datetime(2030, 1, 15, 12, 0, tzinfo=dt.UTC)
    marker = tmp_path / ".last_success"
    monkeypatch.setattr(settings, "BACKUP_STALE_HOURS", 36)

    monkeypatch.setattr(settings, "BACKUP_STATUS_FILE", "")
    assert backup_check.read_backup_state(now).status is backup_check.BackupStatus.NOT_CONFIGURED

    monkeypatch.setattr(settings, "BACKUP_STATUS_FILE", str(marker))
    # configured path, but the backup service never ran here: not configured, not a failure
    state = backup_check.read_backup_state(now)
    assert state.status is backup_check.BackupStatus.NOT_CONFIGURED and state.healthy

    marker.write_text("ok 2030-01-15T02:00:00Z finpilot-x.dump.age\n")
    assert backup_check.read_backup_state(now).status is backup_check.BackupStatus.FRESH
    marker.write_text("ok 2030-01-13T02:00:00Z finpilot-x.dump.age\n")
    stale = backup_check.read_backup_state(now)
    assert stale.status is backup_check.BackupStatus.STALE and not stale.healthy


async def test_backup_check_job_reports_without_failing_when_unconfigured(db, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "BACKUP_STATUS_FILE", "")
    outcome = await execute_job(db, backup_check.JOB, None)
    assert outcome.status == "skipped" and outcome.error == "not configured"

    marker = tmp_path / ".last_success"
    marker.write_text("ok 2000-01-01T00:00:00Z f\n")
    monkeypatch.setattr(settings, "BACKUP_STATUS_FILE", str(marker))
    stale = await execute_job(db, backup_check.JOB, None)
    assert stale.status == "failed" and "stale" in (stale.error or "")


async def test_backup_started_but_never_succeeded(tmp_path, monkeypatch):
    import os

    started = tmp_path / ".started"
    started.write_text("")
    monkeypatch.setattr(settings, "BACKUP_STATUS_FILE", str(tmp_path / ".last_success"))
    assert backup_check.read_backup_state().status is backup_check.BackupStatus.PENDING
    old = dt.datetime.now(dt.UTC).timestamp() - 48 * 3600
    os.utime(started, (old, old))
    assert backup_check.read_backup_state().status is backup_check.BackupStatus.MISSING


def test_registry_has_the_shipped_jobs():
    names = set(all_jobs())
    assert {
        "portfolio_snapshot",
        "quotes_refresh",
        "classifier_train",
        "classifier_train_queued",
        "session_cleanup",
        "raw_purge",
        "backup_check",
    } <= names


async def test_quotes_refresh_stores_each_fresh_quote_as_the_days_close(db, user_id):
    from app.models.portfolio import DailyClose

    await _seed_position(db, user_id)
    now = dt.datetime.now(dt.UTC)

    async def fake_batch(symbols, cache_ttl=None, *, db=None):
        return {
            "AAPL": {"price": Decimal("101.5"), "currency": "USD", "as_of": now, "quote_fetch_failed": False}
        }

    with patch("app.jobs.quotes.get_quotes_batch", fake_batch):
        await quotes.run(db, _ctx("quotes_refresh"))
    row = (await db.execute(select(DailyClose))).scalar_one()
    assert (row.symbol, row.close_date, row.close, row.currency, row.source) == (
        "AAPL", now.date(), Decimal("101.5"), "USD", "quote",
    )  # fmt: skip
