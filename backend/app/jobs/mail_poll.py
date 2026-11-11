"""Read the notification mails of every user with a mailbox (plan C.5, `app.mail.reader`).

The job ticks every minute; each user's own interval (`mail_poll_minutes`, default 5, 0 = off) and
backoff decide whether a tick polls (`reader.is_due`). A tick that is not due writes no `job_runs`
row at all, only real runs are recorded. A manual run (CLI, the sync endpoint) ignores the interval
and the backoff.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs.registry import Every, Job, JobContext, JobResult, register
from app.mail import reader
from app.models.enums import JobStatus
from app.models.user import User

JOB_NAME = "mail_poll"
TICK_SECONDS = 60


async def run(db: AsyncSession, ctx: JobContext) -> JobResult:
    if ctx.user_id is None:
        return JobResult(status=JobStatus.SKIPPED)
    user = await db.get(User, ctx.user_id)
    if user is None:
        return JobResult(status=JobStatus.SKIPPED)
    result = await reader.poll_mailbox(db, user, force=ctx.manual)
    if result.state == reader.SKIPPED:
        return JobResult(status=JobStatus.SKIPPED, note=result.reason)
    if result.state == reader.FAILED:
        return JobResult(
            items=result.created, status=JobStatus.FAILED, note=f"Mail connection failed: {result.reason}"
        )
    note = f"{result.rejected_total} rejected" if result.rejected_total else None
    return JobResult(items=result.created, note=note)


async def due(db: AsyncSession, user_id: str | None) -> bool:
    return user_id is not None and await reader.is_due(db, user_id)


JOB = register(Job(JOB_NAME, Every(TICK_SECONDS), per_user=True, run=run, timeout_s=180, due=due))
