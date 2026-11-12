"""Poll the mailbox now: the dashboard button and the agent API both run the `mail_poll` job.

Debounced per user: one manual run per minute. A request that arrives while a run is in flight
waits for it, and one that arrives within a minute of the last run gets that run's status back,
so a button mashed (or an agent in a loop) cannot hammer the mail server or the job table."""

import asyncio
import datetime as dt
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.jobs import mail_poll
from app.jobs.runner import execute_job
from app.models.enums import JobStatus

DEBOUNCE = dt.timedelta(minutes=1)

# The API runs one process (rate limits need that too), so memory is the right place.
_last: dict[str, tuple[dt.datetime, dict[str, Any]]] = {}
_inflight: dict[str, "asyncio.Future[dict[str, Any]]"] = {}


def _forget_old(now: dt.datetime) -> None:
    for user_id in [u for u, (at, _) in _last.items() if now - at >= DEBOUNCE]:
        del _last[user_id]


async def _run(db: AsyncSession, user_id: str) -> dict[str, Any]:
    outcome = await execute_job(db, mail_poll.JOB, user_id, manual=True)
    failed = outcome.status == JobStatus.FAILED
    return {
        "status": "failed" if failed else "ok",
        "new_transactions": outcome.items,
        "balance": None,
        "errors": [outcome.error] if failed and outcome.error else [],
    }


async def poll_now(db: AsyncSession, user_id: str) -> dict[str, Any]:
    """Run the `mail_poll` job for the user, ignoring its interval and backoff (at most once a minute)."""
    now = clock.utcnow()
    _forget_old(now)
    recent = _last.get(user_id)
    if recent is not None:
        return dict(recent[1])
    running = _inflight.get(user_id)
    if running is not None:
        return dict(await asyncio.shield(running))
    future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
    _inflight[user_id] = future
    try:
        result = await _run(db, user_id)
    except BaseException as exc:
        if not future.done():
            future.set_exception(exc)
            future.exception()  # mark retrieved when nobody else waited
        raise
    else:
        future.set_result(result)
        _last[user_id] = (clock.utcnow(), result)
        return dict(result)
    finally:
        _inflight.pop(user_id, None)
