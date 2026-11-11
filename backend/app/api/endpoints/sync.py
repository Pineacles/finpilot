import asyncio
import dataclasses
from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy import desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core import clock
from app.core.database import get_db
from app.jobs import mail_poll
from app.jobs.runner import execute_job
from app.mail import config as mail_config
from app.mail import imap_client
from app.models.enums import JobStatus
from app.models.jobs import JobRun
from app.models.ledger import MailCursor
from app.models.user import User
from app.schemas.stock import SyncStatusResponse
from app.schemas.sync import GmailPollResponse, MailTestResponse

router = APIRouter(prefix="/api/sync", tags=["sync"])

# API source name -> job. Rows are the user's own or global (user_id null, e.g. quotes, backup).
# The source name "gmail" is kept for the current settings page; the reader works with any IMAP provider.
_JOBS = {
    "gmail": mail_poll.JOB_NAME,
    "portfolio_snapshot": "portfolio_snapshot",
    "quotes": "quotes_refresh",
    "backup": "backup_check",
}


@router.post("/gmail", response_model=GmailPollResponse)
async def trigger_gmail_poll(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Poll the mailbox now (the `mail_poll` job for the caller, ignoring interval and backoff)."""
    outcome = await execute_job(db, mail_poll.JOB, user.id, manual=True)
    failed = outcome.status == JobStatus.FAILED
    return {
        "status": "failed" if failed else "ok",
        "new_transactions": outcome.items,
        "balance": None,
        "errors": [outcome.error] if failed and outcome.error else [],
    }


@router.post("/gmail/test", response_model=MailTestResponse)
async def test_mail_connection(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Connect with the saved mail settings and open the folder read only.

    The answer is success or a fixed failure text: server responses are never echoed.
    """
    try:
        settings = await mail_config.load(db, user.id)
    except mail_config.MailConfigError:
        settings = None
    if settings is None:
        report = imap_client.ConnectionReport(
            False, "config", imap_client.CONFIG, "The mail settings are incomplete or invalid."
        )
    else:
        report = await asyncio.to_thread(imap_client.check_connection, settings.imap)
    return dataclasses.asdict(report)


async def _mail_state(db: AsyncSession, user_id: str) -> dict[str, datetime | str | int | None]:
    """Failure state of the user's mailbox: the cursor that has been failing longest, else the last success."""
    cursors = (await db.execute(select(MailCursor).where(MailCursor.user_id == user_id))).scalars().all()
    if not cursors:
        return {}
    failing = [c for c in cursors if c.failure_count > 0]
    if failing:
        worst = min(failing, key=lambda c: c.failing_since or clock.utcnow())
        return {
            "error_class": worst.last_error,
            "failing_since": worst.failing_since,
            "backoff_until": worst.next_attempt_at,
            "consecutive_failures": worst.failure_count,
            "last_success_at": worst.last_success_at,
        }
    return {"last_success_at": max((c.last_success_at for c in cursors if c.last_success_at), default=None)}


@router.get("/status", response_model=list[SyncStatusResponse])
async def get_sync_status(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    results = []
    for source in _JOBS:
        result = await db.execute(
            select(JobRun)
            .where(
                or_(JobRun.user_id == user.id, JobRun.user_id.is_(None)),
                JobRun.job == _JOBS[source],
                JobRun.status.notin_((JobStatus.RUNNING, JobStatus.SKIPPED)),
            )
            .order_by(desc(JobRun.started_at))
            .limit(1)
        )
        log = result.scalar_one_or_none()
        extra = await _mail_state(db, user.id) if source == "gmail" else {}
        if log:
            results.append(
                SyncStatusResponse(
                    source=source,
                    status="success" if log.status == "ok" else log.status,
                    records_synced=log.items,
                    synced_at=log.finished_at or log.started_at,
                    error_message=log.error,
                    **extra,
                )
            )
        else:
            results.append(
                SyncStatusResponse(
                    source=source,
                    status="never",
                    records_synced=0,
                    synced_at=None,
                    error_message=None,
                    **extra,
                )
            )
    return results
