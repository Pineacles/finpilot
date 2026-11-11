"""Pending rows past their time to live become `void / expired` (plan B.5), daily at 03:15 app time.

The rows stay for audit and can still be revived by a very late statement or restored from the
review queue. The job writes only the count to `job_runs`.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.ingest.expire import expire_pending
from app.jobs.registry import DailyAt, Job, JobContext, JobResult, register


async def run(db: AsyncSession, ctx: JobContext) -> JobResult:
    expired = await expire_pending(db, ctx.now)
    await db.commit()
    return JobResult(items=expired)


JOB = register(Job("pending_expiry", DailyAt(3, 15), per_user=False, run=run, timeout_s=120))
