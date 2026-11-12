"""The manual mail poll runs once a minute per user; repeats get the first run's status."""

import asyncio
import datetime as dt

import pytest

from app.core import clock
from app.models.enums import JobStatus
from app.services import mail_sync


class Outcome:
    def __init__(self, items: int) -> None:
        self.status = JobStatus.OK
        self.items = items
        self.error = None


@pytest.fixture(autouse=True)
def _clean_state():
    mail_sync._last.clear()
    mail_sync._inflight.clear()
    yield
    mail_sync._last.clear()
    mail_sync._inflight.clear()


@pytest.fixture
def now(monkeypatch):
    state = {"t": dt.datetime(2030, 1, 1, tzinfo=dt.UTC)}
    monkeypatch.setattr(clock, "utcnow", lambda: state["t"])
    return state


async def test_second_request_within_a_minute_returns_the_first_status(monkeypatch, now):
    calls = []

    async def fake(db, job, user_id, manual):
        calls.append(user_id)
        return Outcome(len(calls))

    monkeypatch.setattr(mail_sync, "execute_job", fake)
    first = await mail_sync.poll_now(None, "u1")
    second = await mail_sync.poll_now(None, "u1")
    assert first == second and first["new_transactions"] == 1
    assert calls == ["u1"]
    assert (await mail_sync.poll_now(None, "u2"))["new_transactions"] == 2  # other users are separate
    now["t"] += dt.timedelta(seconds=61)
    assert (await mail_sync.poll_now(None, "u1"))["new_transactions"] == 3
    assert len(mail_sync._last) <= 2  # old entries are pruned


async def test_parallel_requests_share_one_run(monkeypatch, now):
    calls = []
    gate = asyncio.Event()

    async def fake(db, job, user_id, manual):
        calls.append(user_id)
        await gate.wait()
        return Outcome(7)

    monkeypatch.setattr(mail_sync, "execute_job", fake)
    tasks = [asyncio.create_task(mail_sync.poll_now(None, "u1")) for _ in range(5)]
    await asyncio.sleep(0.05)
    gate.set()
    results = await asyncio.gather(*tasks)
    assert calls == ["u1"]
    assert all(r["new_transactions"] == 7 for r in results)


async def test_a_failed_run_is_not_cached_as_success_and_can_be_retried(monkeypatch, now):
    attempts = []

    async def fake(db, job, user_id, manual):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("boom")
        return Outcome(1)

    monkeypatch.setattr(mail_sync, "execute_job", fake)
    with pytest.raises(RuntimeError):
        await mail_sync.poll_now(None, "u1")
    assert (await mail_sync.poll_now(None, "u1"))["status"] == "ok"
