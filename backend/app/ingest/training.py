"""Ask for a classifier training run after an import (plan C.3 step 5, C.5).

Training scikit-learn models must not run inside a request. The jobs runner (P2-05) owns the
`classifier_train` job; until its `enqueue` exists, a request is a `job_runs` row that the job
reads and closes:

    job = 'classifier_train', user_id = <user>, status = 'skipped',
    finished_at IS NULL, error = 'queued'

`status = 'skipped'` keeps the row valid under the table's CHECK constraint and out of the
`running` set; the open `finished_at` is what marks it as a request. The job sets `finished_at`
(and a real status) when it has trained. At most one open request exists per user.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.models.enums import JobStatus
from app.models.jobs import JobRun

JOB_NAME = "classifier_train"
QUEUED_MARKER = "queued"


async def request_training(db: AsyncSession, user_id: str) -> bool:
    """Record that this user's classifier needs training. False when a request is already open."""
    open_request = (
        await db.execute(
            select(JobRun.id).where(
                JobRun.job == JOB_NAME,
                JobRun.user_id == user_id,
                JobRun.finished_at.is_(None),
                JobRun.status == JobStatus.SKIPPED.value,
            )
        )
    ).first()
    if open_request is not None:
        return False
    db.add(
        JobRun(
            user_id=user_id,
            job=JOB_NAME,
            started_at=clock.utcnow(),
            finished_at=None,
            status=JobStatus.SKIPPED.value,
            items=0,
            error=QUEUED_MARKER,
        )
    )
    await db.flush()
    return True
