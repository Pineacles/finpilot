"""Job definitions and the registry the runner schedules from (plan C.5).

A job is a name, a schedule, whether it runs once per user, and an async function.
Job modules register themselves with `register`; `all_jobs()` imports them all.
"""

from __future__ import annotations

import datetime as dt
import importlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import app_tz
from app.models.enums import JobStatus

# Modules that call `register` when imported. A parallel package adds its module here.
JOB_MODULES = (
    "app.jobs.snapshots",
    "app.jobs.quotes",
    "app.jobs.classifier_train",
    "app.jobs.session_cleanup",
    "app.jobs.raw_purge",
    "app.jobs.pending_expiry",
    "app.jobs.backup_check",
    "app.jobs.mail_poll",
)


@dataclass(frozen=True, slots=True)
class Every:
    """Run every `seconds` seconds."""

    seconds: int

    def next_after(self, moment: dt.datetime) -> dt.datetime:
        return moment + dt.timedelta(seconds=self.seconds)


@dataclass(frozen=True, slots=True)
class DailyAt:
    """Run once a day at `hour:minute` wall-clock time in `tz` (default: the app timezone)."""

    hour: int
    minute: int = 0
    tz: ZoneInfo | None = None

    def next_after(self, moment: dt.datetime) -> dt.datetime:
        """The first slot strictly after `moment` (an aware instant), as an aware UTC instant."""
        zone = self.tz or app_tz()
        local = moment.astimezone(zone)
        day = local.date()
        for _ in range(3):
            slot = dt.datetime.combine(day, dt.time(self.hour, self.minute), tzinfo=zone)
            slot_utc = slot.astimezone(dt.UTC)
            if slot_utc > moment:
                return slot_utc
            day += dt.timedelta(days=1)
        raise AssertionError("unreachable: a daily slot exists within two days")  # pragma: no cover


Schedule = Every | DailyAt


@dataclass(frozen=True, slots=True)
class JobContext:
    """What one run knows: which job, for whom (None for a global job) and when it started."""

    job: str
    user_id: str | None
    now: dt.datetime
    manual: bool = False  # started by a person (CLI, sync endpoint) rather than by the schedule


@dataclass(frozen=True, slots=True)
class JobResult:
    """Outcome a job returns. `note` goes into job_runs.error: write it fixed and generic,
    never with amounts, merchant names, e-mail contents or credentials."""

    items: int = 0
    status: str = JobStatus.OK
    note: str | None = None


JobFn = Callable[[AsyncSession, JobContext], Awaitable[JobResult]]
# Optional cheap check before a scheduled run: False means "nothing to do now", and no run row is written.
DueFn = Callable[[AsyncSession, str | None], Awaitable[bool]]


@dataclass(frozen=True, slots=True)
class Job:
    name: str
    schedule: Schedule
    per_user: bool
    run: JobFn
    timeout_s: int = 300
    due: DueFn | None = None  # skipped for manual runs


_REGISTRY: dict[str, Job] = {}


def register(job: Job) -> Job:
    if len(job.name) > 64:
        raise ValueError("job name longer than 64 characters")
    _REGISTRY[job.name] = job
    return job


def all_jobs() -> dict[str, Job]:
    """Every registered job by name (imports the job modules first)."""
    for module in JOB_MODULES:
        importlib.import_module(module)
    return dict(_REGISTRY)
