"""The runner: lock, schedule, isolation of failures, timeouts, shutdown, what job_runs may hold."""

from __future__ import annotations

import asyncio
import datetime as dt
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import settings
from app.jobs.registry import DailyAt, Every, Job, JobContext, JobResult
from app.jobs.runner import ERROR_MAX, Runner, execute_job
from app.models.jobs import JobRun

NOW = dt.datetime(2030, 1, 15, 12, 0, tzinfo=dt.UTC)


def _factory(db: AsyncSession):
    """One shared test session: runs take turns on it (production gives each run its own session)."""
    turn = asyncio.Lock()

    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        async with turn:
            yield db

    return factory


def _runner(db: AsyncSession, engine: AsyncEngine, jobs: list[Job], **kwargs) -> Runner:
    kwargs.setdefault("jitter_s", 0)
    kwargs.setdefault("clock", lambda: NOW)
    return Runner(jobs, engine=engine, session_factory=_factory(db), **kwargs)


async def _ok(db: AsyncSession, ctx: JobContext) -> JobResult:
    return JobResult(items=3)


async def _rows(db: AsyncSession, job: str) -> list[JobRun]:
    result = await db.execute(select(JobRun).where(JobRun.job == job).order_by(JobRun.id))
    return list(result.scalars().all())


async def test_only_one_runner_holds_lock(engine, db):
    first = _runner(db, engine, [])
    second = _runner(db, engine, [])
    try:
        results = [await first.acquire_lock(), await second.acquire_lock()]
        assert sorted(results) == [False, True]
        assert first.holds_lock != second.holds_lock
    finally:
        await first.release_lock()
        await second.release_lock()
    # released: a new runner can take it
    third = _runner(db, engine, [])
    try:
        assert await third.acquire_lock()
    finally:
        await third.release_lock()


async def test_failing_job_does_not_stop_loop(engine, db):
    calls: list[str] = []

    async def boom(db_: AsyncSession, ctx: JobContext) -> JobResult:
        calls.append("boom")
        raise RuntimeError("kaput")

    async def fine(db_: AsyncSession, ctx: JobContext) -> JobResult:
        calls.append("fine")
        return JobResult(items=1)

    jobs = [Job("t_boom", Every(60), False, boom), Job("t_fine", Every(60), False, fine)]
    runner = _runner(db, engine, jobs)
    await runner.seed_schedule(NOW)
    for tick in range(2):
        runner.tick(NOW + dt.timedelta(minutes=tick))
        await runner.wait_idle()
    assert calls.count("boom") == 2 and calls.count("fine") == 2
    assert [r.status for r in await _rows(db, "t_boom")] == ["failed", "failed"]
    assert [r.status for r in await _rows(db, "t_fine")] == ["ok", "ok"]


async def test_timeout_marks_failed(db):
    async def slow(db_: AsyncSession, ctx: JobContext) -> JobResult:
        await asyncio.sleep(5)
        return JobResult()

    outcome = await execute_job(db, Job("t_slow", Every(60), False, slow, timeout_s=0.05), None)  # type: ignore[arg-type]
    assert outcome.status == "failed"
    row = (await _rows(db, "t_slow"))[0]
    assert row.status == "failed" and row.finished_at is not None and "Timeout" in (row.error or "")


def test_daily_at_uses_app_timezone(monkeypatch):
    monkeypatch.setattr(settings, "APP_TIMEZONE", "Europe/Zurich")
    schedule = DailyAt(3, 15)
    # 2030-01-15 01:00 UTC is 02:00 in Zurich (CET): the next 03:15 is that morning, 02:15 UTC.
    assert schedule.next_after(dt.datetime(2030, 1, 15, 1, 0, tzinfo=dt.UTC)) == dt.datetime(
        2030, 1, 15, 2, 15, tzinfo=dt.UTC
    )
    # In summer Zurich is UTC+2: 03:15 local is 01:15 UTC.
    assert schedule.next_after(dt.datetime(2030, 7, 15, 0, 0, tzinfo=dt.UTC)) == dt.datetime(
        2030, 7, 15, 1, 15, tzinfo=dt.UTC
    )
    # after today's slot: tomorrow
    assert schedule.next_after(dt.datetime(2030, 1, 15, 3, 0, tzinfo=dt.UTC)) == dt.datetime(
        2030, 1, 16, 2, 15, tzinfo=dt.UTC
    )
    assert DailyAt(3, 15, tz=ZoneInfo("UTC")).next_after(dt.datetime(2030, 1, 15, 1, 0, tzinfo=dt.UTC)) == (
        dt.datetime(2030, 1, 15, 3, 15, tzinfo=dt.UTC)
    )


async def test_job_run_rows_have_no_amounts(db):
    async def leaky(db_: AsyncSession, ctx: JobContext) -> JobResult:
        raise ValueError("could not book CHF 1234.50 for owner@example.test at Coffee Shop")

    outcome = await execute_job(db, Job("t_leaky", Every(60), False, leaky), None)
    row = (await _rows(db, "t_leaky"))[0]
    assert row.status == "failed" and row.error == "ValueError"
    for text_ in (outcome.error or "", row.error or ""):
        assert "1234" not in text_ and "@" not in text_ and "Coffee" not in text_


async def test_job_error_message_is_scrubbed(db):
    from app.jobs.runner import JobError

    async def noted(db_: AsyncSession, ctx: JobContext) -> JobResult:
        raise JobError("bad row for owner@example.test amount 99.50 " + "x" * 400)

    await execute_job(db, Job("t_noted", Every(60), False, noted), None)
    error = (await _rows(db, "t_noted"))[0].error or ""
    assert "@" not in error and "99" not in error and len(error) <= ERROR_MAX
    assert error.startswith("JobError: bad row for [email]")


async def test_missed_runs_collapse_to_one(engine, db):
    job = Job("t_missed", Every(3600), False, _ok)
    old = NOW - dt.timedelta(days=3)
    db.add(JobRun(job="t_missed", started_at=old, finished_at=old, status="ok", items=0))
    await db.flush()
    runner = _runner(db, engine, [job])
    await runner.seed_schedule(NOW)
    runner.tick(NOW)
    await runner.wait_idle()
    runner.tick(NOW + dt.timedelta(seconds=1))
    await runner.wait_idle()
    assert len(await _rows(db, "t_missed")) == 2  # the seeded old row plus exactly one catch-up run
    assert runner.next_due("t_missed") == NOW + dt.timedelta(hours=1)


async def test_daily_job_missed_while_down_runs_once(engine, db):
    job = Job("t_daily", DailyAt(2, 0, tz=ZoneInfo("UTC")), False, _ok)
    old = NOW - dt.timedelta(days=5)
    db.add(JobRun(job="t_daily", started_at=old, finished_at=old, status="ok", items=0))
    await db.flush()
    runner = _runner(db, engine, [job])
    await runner.seed_schedule(NOW)
    runner.tick(NOW)
    await runner.wait_idle()
    assert len(await _rows(db, "t_daily")) == 2
    assert runner.next_due("t_daily") == dt.datetime(2030, 1, 16, 2, 0, tzinfo=dt.UTC)


async def test_job_that_never_ran_waits_for_its_slot(engine, db):
    runner = _runner(db, engine, [Job("t_new_daily", DailyAt(23, 45, tz=ZoneInfo("UTC")), False, _ok)])
    await runner.seed_schedule(NOW)
    assert runner.tick(NOW) == []
    assert runner.next_due("t_new_daily") == dt.datetime(2030, 1, 15, 23, 45, tzinfo=dt.UTC)


async def test_jitter_spreads_due_times(engine, db):
    jobs = [Job(f"t_j{i}", Every(60), False, _ok) for i in range(3)]
    values = iter([0.0, 0.5, 1.0])
    runner = _runner(db, engine, jobs, jitter_s=10, rng=lambda: next(values))
    await runner.seed_schedule(NOW)
    due = [runner.next_due(j.name) for j in jobs]
    assert due == [NOW, NOW + dt.timedelta(seconds=5), NOW + dt.timedelta(seconds=10)]


async def test_per_user_job_runs_once_per_user(engine, db, user):
    a, b = await user(), await user()
    seen: list[str | None] = []

    async def per_user(db_: AsyncSession, ctx: JobContext) -> JobResult:
        seen.append(ctx.user_id)
        return JobResult(items=1)

    runner = _runner(db, engine, [Job("t_users", Every(60), True, per_user)])
    await runner.seed_schedule(NOW)
    runner.tick(NOW)
    await runner.wait_idle()
    assert {a.id, b.id} <= set(seen)
    rows = await _rows(db, "t_users")
    assert {r.user_id for r in rows} >= {a.id, b.id}


async def test_shutdown_cancels_a_running_job_cleanly(engine, db):
    started = asyncio.Event()

    async def hang(db_: AsyncSession, ctx: JobContext) -> JobResult:
        started.set()
        await asyncio.sleep(60)
        return JobResult()

    runner = _runner(db, engine, [Job("t_hang", Every(60), False, hang)], tick_s=0.01)
    await runner.seed_schedule(NOW)
    runner.start()
    await asyncio.wait_for(started.wait(), timeout=5)
    await asyncio.wait_for(runner.stop(), timeout=5)
    assert not runner.holds_lock
    row = (await _rows(db, "t_hang"))[0]
    assert row.status == "failed" and row.error == "Cancelled" and row.finished_at is not None
    # the lock is free again
    other = _runner(db, engine, [])
    try:
        assert await other.acquire_lock()
    finally:
        await other.release_lock()


async def test_running_job_is_not_started_twice(engine, db):
    gate = asyncio.Event()
    count = 0

    async def waits(db_: AsyncSession, ctx: JobContext) -> JobResult:
        nonlocal count
        count += 1
        await gate.wait()
        return JobResult()

    runner = _runner(db, engine, [Job("t_once", Every(1), False, waits)])
    await runner.seed_schedule(NOW)
    runner.tick(NOW)
    await asyncio.sleep(0.05)
    runner.tick(NOW + dt.timedelta(seconds=5))
    await asyncio.sleep(0.05)
    assert count == 1
    gate.set()
    await runner.wait_idle()


async def test_stale_running_rows_are_marked_interrupted(engine, db):
    old = NOW - dt.timedelta(days=1)
    db.add(JobRun(job="t_dead", started_at=old, status="running", items=0))
    await db.flush()
    runner = _runner(db, engine, [Job("t_dead", Every(60), False, _ok)])
    await runner.seed_schedule(NOW)
    row = (await _rows(db, "t_dead"))[0]
    assert row.status == "failed" and row.error == "Interrupted"
