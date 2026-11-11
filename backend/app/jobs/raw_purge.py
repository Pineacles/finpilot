"""Clear stored raw notification text after the retention period (daily).

Only `notifications.raw_text_enc` is cleared; the parsed fields and the ledger rows stay.
"""

import datetime as dt

from sqlalchemy import update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.jobs.registry import DailyAt, Job, JobContext, JobResult, register
from app.models.ledger import Notification


async def run(db: AsyncSession, ctx: JobContext) -> JobResult:
    cutoff = ctx.now - dt.timedelta(days=settings.RAW_PAYLOAD_RETENTION_DAYS)
    result = await db.execute(
        update(Notification)
        .where(Notification.raw_text_enc.is_not(None), Notification.received_at < cutoff)
        .values(raw_text_enc=None)
    )
    await db.commit()
    assert isinstance(result, CursorResult)
    return JobResult(items=result.rowcount)


JOB = register(Job("raw_purge", DailyAt(3, 40), per_user=False, run=run, timeout_s=120))
