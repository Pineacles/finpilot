"""Clear stored raw payloads after the retention period (daily): the raw text of notifications
(`notifications.raw_text_enc`) and the encrypted copies of uploaded statement files
(`import_batches.raw_enc`). Parsed fields, batches and ledger rows stay.
"""

import datetime as dt

from sqlalchemy import update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.jobs.registry import DailyAt, Job, JobContext, JobResult, register
from app.models.ledger import ImportBatch, Notification


async def run(db: AsyncSession, ctx: JobContext) -> JobResult:
    cutoff = ctx.now - dt.timedelta(days=settings.RAW_PAYLOAD_RETENTION_DAYS)
    result = await db.execute(
        update(Notification)
        .where(Notification.raw_text_enc.is_not(None), Notification.received_at < cutoff)
        .values(raw_text_enc=None)
    )
    files = await db.execute(
        update(ImportBatch)
        .where(ImportBatch.raw_enc.is_not(None), ImportBatch.created_at < cutoff)
        .values(raw_enc=None)
    )
    await db.commit()
    assert isinstance(result, CursorResult)
    assert isinstance(files, CursorResult)
    return JobResult(items=result.rowcount + files.rowcount)


JOB = register(Job("raw_purge", DailyAt(3, 40), per_user=False, run=run, timeout_s=120))
