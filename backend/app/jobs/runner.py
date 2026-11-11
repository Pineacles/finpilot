"""The in-process job runner (plan C.5).

One asyncio task, started in the FastAPI lifespan when `JOBS_ENABLED`. It holds a Postgres
advisory lock on a dedicated connection, so a second process (another replica) waits instead of
double-running. Each run gets its own session, a `job_runs` row, a timeout and its own exception
boundary. Blocking work (scikit-learn, PDF) must go through `asyncio.to_thread` inside the job.

What lands in `job_runs.error` is deliberately thin: the exception class, and the message only
for `JobError` (written to be safe), scrubbed of e-mail addresses and digits. Messages of other
exceptions can carry amounts, merchant names or mail text, so they are never stored or logged.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
import random
import re
from collections.abc import Callable, Iterable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from app.core.clock import utcnow
from app.jobs.registry import Every, Job, JobContext
from app.models.enums import JobStatus
from app.models.jobs import JobRun
from app.models.user import User

logger = logging.getLogger(__name__)

# Constant key of the runner lock (a bigint; spells "FIN JOBS" in ASCII).
LOCK_KEY = 0x46494E204A4F4253
ERROR_MAX = 200
_EMAIL = re.compile(r"\S+@\S+")
_DIGITS = re.compile(r"\d+")

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class JobError(Exception):
    """A failure whose message is safe to store: no amounts, names, mail text or secrets."""


def describe_error(exc: BaseException) -> str:
    """Short error class and, for `JobError` only, its scrubbed message."""
    name = type(exc).__name__
    if isinstance(exc, JobError) and str(exc):
        message = _DIGITS.sub("#", _EMAIL.sub("[email]", str(exc)))
        return f"{name}: {message}"[:ERROR_MAX]
    return name[:ERROR_MAX]


@dataclass(frozen=True, slots=True)
class RunOutcome:
    job: str
    user_id: str | None
    status: str
    items: int
    error: str | None


async def _finish(db: AsyncSession, run_id: int, outcome: RunOutcome, finished: dt.datetime) -> None:
    await db.execute(
        update(JobRun)
        .where(JobRun.id == run_id)
        .values(finished_at=finished, status=outcome.status, items=outcome.items, error=outcome.error)
    )
    await db.commit()


async def _is_due(db: AsyncSession, job: Job, user_id: str | None) -> bool:
    """The job's own due check; a check that fails counts as due, so the run is recorded and fails visibly."""
    assert job.due is not None
    try:
        return await job.due(db, user_id)
    except Exception as exc:
        logger.warning("job %s: due check failed: %s", job.name, type(exc).__name__)
        await db.rollback()
        return True


async def execute_job(
    db: AsyncSession,
    job: Job,
    user_id: str | None,
    *,
    clock: Callable[[], dt.datetime] = utcnow,
    manual: bool = False,
) -> RunOutcome:
    """Run `job` once on `db` and record it. Never raises (except for cancellation, which is
    recorded as a failed run first): the caller's loop must survive any job."""
    if job.due is not None and not manual and not await _is_due(db, job, user_id):
        return RunOutcome(job.name, user_id, JobStatus.SKIPPED, 0, None)  # not a real run: no row
    started = clock()
    row = JobRun(user_id=user_id, job=job.name, started_at=started, status=JobStatus.RUNNING, items=0)
    db.add(row)
    await db.flush()
    run_id = row.id
    await db.commit()

    status: str = JobStatus.FAILED
    items = 0
    error: str | None = None
    try:
        result = await asyncio.wait_for(
            job.run(db, JobContext(job=job.name, user_id=user_id, now=started, manual=manual)),
            timeout=job.timeout_s,
        )
        await db.commit()
        status, items, error = result.status, result.items, result.note
    except asyncio.CancelledError:
        await _record_after_failure(db, run_id, job, user_id, "Cancelled", clock)
        raise
    except TimeoutError:
        error = f"Timeout after {job.timeout_s}s"
    except Exception as exc:
        error = describe_error(exc)
    outcome = RunOutcome(job.name, user_id, status, items, error)
    await _record_after_failure(db, run_id, job, user_id, None, clock, outcome)
    log = logger.info if outcome.status != JobStatus.FAILED else logger.warning
    log("job %s finished: %s (%d items)%s", job.name, outcome.status, items, f" {error}" if error else "")
    return outcome


async def _record_after_failure(
    db: AsyncSession,
    run_id: int,
    job: Job,
    user_id: str | None,
    cancelled_note: str | None,
    clock: Callable[[], dt.datetime],
    outcome: RunOutcome | None = None,
) -> None:
    """Write the final state of a run row after a rollback (the session may be unusable after a cancel)."""
    final = outcome or RunOutcome(job.name, user_id, JobStatus.FAILED, 0, cancelled_note)
    with contextlib.suppress(Exception):
        await db.rollback()
    try:
        await _finish(db, run_id, final, clock())
    except Exception as exc:
        logger.error("could not record the end of job %s: %s", job.name, type(exc).__name__)


class Runner:
    def __init__(
        self,
        jobs: Iterable[Job],
        *,
        engine: AsyncEngine,
        session_factory: SessionFactory,
        tick_s: float = 15,
        jitter_s: float = 30,
        lock_retry_s: float = 30,
        clock: Callable[[], dt.datetime] = utcnow,
        rng: Callable[[], float] = random.random,
    ) -> None:
        self.jobs = {j.name: j for j in jobs}
        self._engine = engine
        self._factory = session_factory
        self._tick_s = tick_s
        self._jitter_s = jitter_s
        self._lock_retry_s = lock_retry_s
        self._clock = clock
        self._rng = rng
        self._lock_conn: AsyncConnection | None = None
        self._next_due: dict[str, dt.datetime] = {}
        self._inflight: dict[str, asyncio.Task[None]] = {}
        self._task: asyncio.Task[None] | None = None
        self.heartbeat: dt.datetime | None = None

    # --- lock -------------------------------------------------------------------------------

    @property
    def holds_lock(self) -> bool:
        return self._lock_conn is not None

    async def acquire_lock(self) -> bool:
        """Try to become the one runner. True when this runner holds the lock (now or already)."""
        if self._lock_conn is not None:
            return True
        conn = await self._engine.connect()
        try:
            conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
            got = (await conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY})).scalar_one()
        except BaseException:
            await conn.close()
            raise
        if not got:
            await conn.close()
            return False
        self._lock_conn = conn
        return True

    async def release_lock(self) -> None:
        conn, self._lock_conn = self._lock_conn, None
        if conn is None:
            return
        try:
            await conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
        except Exception:
            await conn.invalidate()  # closing the server connection drops the lock too
        finally:
            await conn.close()

    async def _lock_alive(self) -> bool:
        if self._lock_conn is None:
            return False
        try:
            await self._lock_conn.execute(text("SELECT 1"))
        except Exception:
            logger.warning("job runner lock connection lost")
            await self.release_lock()
            return False
        return True

    # --- schedule ---------------------------------------------------------------------------

    def _jitter(self) -> dt.timedelta:
        return dt.timedelta(seconds=self._rng() * self._jitter_s)

    async def seed_schedule(self, now: dt.datetime | None = None) -> None:
        """Set the first due time of every job from its last recorded run.

        A slot missed while the app was down makes the job due once (not once per missed slot);
        a job that never ran is due after a jittered delay if it is interval-based, and at its
        next daily slot otherwise.
        """
        now = now or self._clock()
        async with self._factory() as db:
            rows = await db.execute(select(JobRun.job, func.max(JobRun.started_at)).group_by(JobRun.job))
            last_run = {name: when for name, when in rows.all()}
            await self._mark_interrupted(db, now)
        for name, job in self.jobs.items():
            last = last_run.get(name)
            if last is None:
                base = now if isinstance(job.schedule, Every) else job.schedule.next_after(now)
            else:
                base = max(job.schedule.next_after(last), now)
            self._next_due[name] = base + self._jitter()

    async def _mark_interrupted(self, db: AsyncSession, now: dt.datetime) -> None:
        """Rows left `running` by a process that died: we hold the lock, so nothing else is running."""
        grace = dt.timedelta(seconds=max((j.timeout_s for j in self.jobs.values()), default=300) + 60)
        await db.execute(
            update(JobRun)
            .where(JobRun.status == JobStatus.RUNNING, JobRun.started_at < now - grace)
            .values(status=JobStatus.FAILED, finished_at=now, error="Interrupted")
        )
        await db.commit()

    def next_due(self, name: str) -> dt.datetime | None:
        return self._next_due.get(name)

    def tick(self, now: dt.datetime | None = None) -> list[asyncio.Task[None]]:
        """Start every job that is due and not still running. Returns the started tasks."""
        now = now or self._clock()
        started: list[asyncio.Task[None]] = []
        for name, job in self.jobs.items():
            due = self._next_due.get(name)
            if due is None or due > now or name in self._inflight:
                continue
            self._next_due[name] = job.schedule.next_after(now) + self._jitter()
            task = asyncio.create_task(self._run_everywhere(job), name=f"job:{name}")
            self._inflight[name] = task
            task.add_done_callback(self._forget)
            started.append(task)
        return started

    def _forget(self, task: asyncio.Task[None]) -> None:
        name = task.get_name().removeprefix("job:")
        if self._inflight.get(name) is task:
            del self._inflight[name]

    async def wait_idle(self) -> None:
        """Wait until no job is running (tests and shutdown)."""
        while self._inflight:
            await asyncio.gather(*list(self._inflight.values()), return_exceptions=True)
            await asyncio.sleep(0)

    # --- running ----------------------------------------------------------------------------

    async def _user_ids(self) -> list[str]:
        async with self._factory() as db:
            return list((await db.execute(select(User.id).order_by(User.created_at))).scalars().all())

    async def _run_everywhere(self, job: Job) -> None:
        try:
            targets: list[str | None] = list(await self._user_ids()) if job.per_user else [None]
        except Exception as exc:
            logger.error("job %s: could not list users: %s", job.name, type(exc).__name__)
            return
        for user_id in targets:
            try:
                async with self._factory() as db:
                    await execute_job(db, job, user_id, clock=self._clock)
            except Exception as exc:
                logger.error("job %s: run failed outside its boundary: %s", job.name, type(exc).__name__)

    async def run_forever(self) -> None:
        logger.info("job runner started with %d jobs", len(self.jobs))
        try:
            while True:
                self.heartbeat = self._clock()
                try:
                    if await self._step():
                        await asyncio.sleep(self._tick_s)
                    else:
                        await asyncio.sleep(self._lock_retry_s)
                except Exception as exc:
                    logger.error("job runner loop error: %s", type(exc).__name__)
                    await asyncio.sleep(self._tick_s)
        finally:
            await self._shutdown()

    async def _step(self) -> bool:
        """One loop iteration. False while another process holds the lock."""
        if self._lock_conn is None:
            if not await self.acquire_lock():
                return False
            await self.seed_schedule()
        elif not await self._lock_alive():
            return False
        self.tick()
        return True

    async def _shutdown(self) -> None:
        tasks = list(self._inflight.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self.release_lock()
        logger.info("job runner stopped")

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self.run_forever(), name="job-runner")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    def is_alive(self, max_age_s: float | None = None) -> bool:
        """The loop ticked recently (a runner waiting for the lock still counts)."""
        if self._task is None or self._task.done() or self.heartbeat is None:
            return False
        limit = max_age_s if max_age_s is not None else max(self._tick_s, self._lock_retry_s) * 3
        return (self._clock() - self.heartbeat).total_seconds() < limit


def build_default_runner() -> Runner:
    """The runner the app starts: every registered job, the app's engine, sessions and settings."""
    from app.core.config import settings
    from app.core.database import async_session, engine
    from app.jobs.registry import all_jobs

    return Runner(
        all_jobs().values(),
        engine=engine,
        session_factory=async_session,
        tick_s=settings.JOBS_TICK_SECONDS,
        jitter_s=settings.JOBS_JITTER_SECONDS,
    )
