"""Classifier training: nightly for everyone, and on request after an import.

Request interface (for the import pipeline)
-------------------------------------------
`request_training(db, user_id)` stores a durable marker: the internal, unregistered
`user_settings` row `classifier_train_requested` holding the request time (ISO, UTC). It is an
idempotent upsert that only flushes, so it joins the caller's transaction (the marker commits
together with the import). The `classifier_train_queued` job (every 2 minutes) trains each marked
user, then removes the marker unless it was renewed during training. Requesting again before the
job ran simply keeps one marker, so a burst of imports trains once.

Training is CPU-bound; `train_classifier` runs the fit in a worker thread.
"""

from __future__ import annotations

import logging

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.jobs.registry import DailyAt, Every, Job, JobContext, JobResult, register
from app.jobs.runner import JobError
from app.models.enums import JobStatus
from app.models.settings import UserSetting
from app.services import classifier

logger = logging.getLogger(__name__)

REQUEST_KEY = "classifier_train_requested"


async def request_training(db: AsyncSession, user_id: str) -> None:
    """Mark that the user's classifier should be retrained soon. Flushes, never commits."""
    now = utcnow().isoformat()
    stmt = pg_insert(UserSetting).values(user_id=user_id, key=REQUEST_KEY, value=now, is_secret=False)
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=[UserSetting.user_id, UserSetting.key],
            set_={"value": now, "updated_at": utcnow()},
        )
    )
    await db.flush()


def _result(stats: dict[str, object]) -> JobResult:
    if stats.get("status") == "trained":
        samples = stats.get("samples")
        return JobResult(items=samples if isinstance(samples, int) else 0)
    return JobResult(status=JobStatus.SKIPPED, note="not enough categorized transactions")


async def run_nightly(db: AsyncSession, ctx: JobContext) -> JobResult:
    assert ctx.user_id is not None
    return _result(await classifier.train_classifier(db, ctx.user_id))


async def run_queued(db: AsyncSession, ctx: JobContext) -> JobResult:
    requests = (
        await db.execute(select(UserSetting.user_id, UserSetting.value).where(UserSetting.key == REQUEST_KEY))
    ).all()
    trained = failed = 0
    for user_id, marker in requests:
        try:
            stats = await classifier.train_classifier(db, user_id)
            trained += 1 if stats.get("status") == "trained" else 0
        except Exception as exc:
            await db.rollback()
            failed += 1
            logger.warning("queued classifier training failed: %s", type(exc).__name__)
        await db.execute(
            delete(UserSetting).where(
                UserSetting.user_id == user_id, UserSetting.key == REQUEST_KEY, UserSetting.value == marker
            )
        )
        await db.commit()
    if failed:
        raise JobError("training failed for some users")
    return JobResult(items=trained)


NIGHTLY = register(Job("classifier_train", DailyAt(2, 30), per_user=True, run=run_nightly, timeout_s=600))
QUEUED = register(Job("classifier_train_queued", Every(120), per_user=False, run=run_queued, timeout_s=600))
