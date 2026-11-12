"""Poll the mailbox now: the dashboard button and the agent API both run the `mail_poll` job."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs import mail_poll
from app.jobs.runner import execute_job
from app.models.enums import JobStatus


async def poll_now(db: AsyncSession, user_id: str) -> dict[str, Any]:
    """Run the `mail_poll` job for the user, ignoring its interval and backoff."""
    outcome = await execute_job(db, mail_poll.JOB, user_id, manual=True)
    failed = outcome.status == JobStatus.FAILED
    return {
        "status": "failed" if failed else "ok",
        "new_transactions": outcome.items,
        "balance": None,
        "errors": [outcome.error] if failed and outcome.error else [],
    }
