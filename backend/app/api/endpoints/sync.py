from fastapi import APIRouter, Depends
from sqlalchemy import desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.clock import utcnow
from app.core.database import get_db
from app.models.jobs import JobRun
from app.models.user import User
from app.schemas.stock import SyncStatusResponse
from app.schemas.sync import GmailPollResponse

router = APIRouter(prefix="/api/sync", tags=["sync"])

MAIL_POLL_JOB = "mail_poll"
# API source name -> job. Rows are the user's own or global (user_id null, e.g. quotes, backup).
_JOBS = {
    "gmail": MAIL_POLL_JOB,
    "portfolio_snapshot": "portfolio_snapshot",
    "quotes": "quotes_refresh",
    "backup": "backup_check",
}


@router.post("/gmail", response_model=GmailPollResponse)
async def trigger_gmail_poll(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Poll Gmail for new bank notifications."""
    from app.services.gmail_poller import poll_gmail

    result = await poll_gmail(db, user.id)

    now = utcnow()
    db.add(
        JobRun(
            user_id=user.id,
            job=MAIL_POLL_JOB,
            started_at=now,
            finished_at=now,
            status="ok" if not result["errors"] else "failed",
            items=result["new_transactions"],
            error="; ".join(result["errors"])[:500] if result["errors"] else None,
        )
    )
    await db.commit()

    return {
        "status": "ok",
        "new_transactions": result["new_transactions"],
        "balance": result["balance"],
        "errors": result["errors"],
    }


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
                JobRun.status != "running",
            )
            .order_by(desc(JobRun.started_at))
            .limit(1)
        )
        log = result.scalar_one_or_none()
        if log:
            results.append(
                SyncStatusResponse(
                    source=source,
                    status="success" if log.status == "ok" else log.status,
                    records_synced=log.items,
                    synced_at=log.finished_at or log.started_at,
                    error_message=log.error,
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
                )
            )
    return results
