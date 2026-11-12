"""Delete sessions that are past their idle or absolute expiry, and stale login-failure counters (hourly)."""

from sqlalchemy import delete, or_
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs.registry import Every, Job, JobContext, JobResult, register
from app.models.user import UserSession
from app.services.auth.login import prune_failures


async def run(db: AsyncSession, ctx: JobContext) -> JobResult:
    result = await db.execute(
        delete(UserSession).where(
            or_(UserSession.expires_at < ctx.now, UserSession.idle_expires_at < ctx.now)
        )
    )
    await prune_failures(db, ctx.now)
    await db.commit()
    assert isinstance(result, CursorResult)
    return JobResult(items=result.rowcount)


JOB = register(Job("session_cleanup", Every(3600), per_user=False, run=run, timeout_s=60))
