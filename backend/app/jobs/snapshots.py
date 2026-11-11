"""Daily portfolio snapshot per user (plan A.7, C.5)."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs.registry import DailyAt, Job, JobContext, JobResult, register
from app.services.portfolio.snapshots import write_snapshot


async def run(db: AsyncSession, ctx: JobContext) -> JobResult:
    """Upsert today's snapshot for one user; users without positions write nothing."""
    assert ctx.user_id is not None
    snapshot = await write_snapshot(db, ctx.user_id, written_by="job")
    return JobResult(items=0 if snapshot is None else 1)


JOB = register(Job("portfolio_snapshot", DailyAt(23, 45), per_user=True, run=run))
