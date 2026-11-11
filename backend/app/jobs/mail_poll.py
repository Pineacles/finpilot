"""Read the notification mails of every user with a mailbox (plan C.5, `app.mail.reader`).

The job ticks every minute; each user's own interval (`mail_poll_minutes`, default 5, 0 = off) and
backoff decide whether a tick polls. A tick that does nothing is recorded as `skipped` and the
previous skipped row is deleted, so `job_runs` does not fill up. A manual run (CLI, the sync
endpoint) ignores the interval and the backoff.
"""

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs.registry import Every, Job, JobContext, JobResult, register
from app.mail import reader
from app.models.enums import JobStatus
from app.models.jobs import JobRun
from app.models.user import User

JOB_NAME = "mail_poll"
TICK_SECONDS = 60


async def run(db: AsyncSession, ctx: JobContext) -> JobResult:
    if ctx.user_id is None:
        return JobResult(status=JobStatus.SKIPPED)
    # Earlier idle ticks of this user (the running row of this call is not `skipped` yet).
    await db.execute(
        delete(JobRun).where(
            JobRun.job == JOB_NAME, JobRun.user_id == ctx.user_id, JobRun.status == JobStatus.SKIPPED
        )
    )
    await db.commit()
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


JOB = register(Job(JOB_NAME, Every(TICK_SECONDS), per_user=True, run=run, timeout_s=180))
