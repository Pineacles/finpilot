"""Backup freshness: reads the marker the backup service writes after each successful dump.

Three situations matter:
- backups are not configured (no `BACKUP_STATUS_FILE`, or the backup service never ran): this is
  a normal setup, reported as "not configured", never as a failure;
- the last success is older than `BACKUP_STALE_HOURS`, or the service started but never succeeded
  for that long: stale or missing, which the job records as a failed run and /health/ready as degraded;
- otherwise fresh.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.config import settings
from app.jobs.registry import Every, Job, JobContext, JobResult, register
from app.models.enums import JobStatus

STARTED_MARKER = ".started"


class BackupStatus(StrEnum):
    NOT_CONFIGURED = "not_configured"
    FRESH = "fresh"
    PENDING = "pending"  # the service runs, no dump yet, still inside the allowed age
    STALE = "stale"
    MISSING = "missing"  # the service runs but never produced a dump within the allowed age


@dataclass(frozen=True, slots=True)
class BackupState:
    status: BackupStatus
    age_hours: float | None = None

    @property
    def healthy(self) -> bool:
        return self.status not in (BackupStatus.STALE, BackupStatus.MISSING)


def _age_hours(path: Path, now: dt.datetime) -> float:
    modified = dt.datetime.fromtimestamp(path.stat().st_mtime, tz=dt.UTC)
    return max((now - modified).total_seconds(), 0) / 3600


def _marker_time(path: Path) -> dt.datetime | None:
    """Time recorded in an `ok <iso> <file>` marker line, or None when it does not parse."""
    try:
        parts = path.read_text(encoding="utf-8", errors="replace").split()
        if len(parts) >= 2 and parts[0] == "ok":
            return dt.datetime.fromisoformat(parts[1].replace("Z", "+00:00")).astimezone(dt.UTC)
    except (OSError, ValueError):
        return None
    return None


def read_backup_state(now: dt.datetime | None = None) -> BackupState:
    """Backup freshness from the status file (blocking file I/O, a few bytes)."""
    now = now or utcnow()
    configured = settings.BACKUP_STATUS_FILE.strip()
    if not configured:
        return BackupState(BackupStatus.NOT_CONFIGURED)
    marker = Path(configured)
    limit = float(settings.BACKUP_STALE_HOURS)
    try:
        if marker.is_file():
            written = _marker_time(marker)
            age = (now - written).total_seconds() / 3600 if written else _age_hours(marker, now)
            return BackupState(BackupStatus.STALE if age > limit else BackupStatus.FRESH, round(age, 1))
        started = marker.parent / STARTED_MARKER
        if started.is_file():
            age = _age_hours(started, now)
            return BackupState(BackupStatus.MISSING if age > limit else BackupStatus.PENDING, round(age, 1))
    except OSError:
        return BackupState(BackupStatus.NOT_CONFIGURED)
    return BackupState(BackupStatus.NOT_CONFIGURED)


async def run(db: AsyncSession, ctx: JobContext) -> JobResult:
    state = read_backup_state(ctx.now)
    if state.status is BackupStatus.NOT_CONFIGURED:
        return JobResult(status=JobStatus.SKIPPED, note="not configured")
    if state.status is BackupStatus.STALE:
        return JobResult(status=JobStatus.FAILED, note=f"backup stale: last success {state.age_hours} h ago")
    if state.status is BackupStatus.MISSING:
        return JobResult(status=JobStatus.FAILED, note="backup missing: no dump since the service started")
    return JobResult(items=1)


JOB = register(Job("backup_check", Every(3600), per_user=False, run=run, timeout_s=30))
