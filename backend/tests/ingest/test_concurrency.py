"""Imports for one account and one file are serialised (advisory locks), on real commits."""

from __future__ import annotations

import asyncio
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.models.account import Account
from app.models.ledger import Transaction
from app.models.user import User
from tests.ingest.helpers import IBAN, camt, entry, run_import, valiant_csv


@pytest_asyncio.fixture
async def committed_user(engine: AsyncEngine):
    """A user that really exists in the database (other sessions must see it); removed afterwards."""
    user_id = str(uuid.uuid4())
    async with AsyncSession(engine, expire_on_commit=False) as setup:
        setup.add(
            User(id=user_id, email=f"{user_id}@example.test", password_hash="!", display_name="Concurrent")
        )
        await setup.commit()
    yield user_id
    async with AsyncSession(engine) as cleanup:
        await cleanup.execute(delete(User).where(User.id == user_id))
        await cleanup.commit()


async def _total(engine: AsyncEngine, user_id: str) -> int:
    async with AsyncSession(engine) as s:
        return int(
            (
                await s.execute(
                    select(func.count()).select_from(Transaction).where(Transaction.user_id == user_id)
                )
            ).scalar_one()
        )


async def test_same_file_uploaded_twice_at_once_runs_once(engine, committed_user):
    data = camt(
        [entry("2026-03-05", "-12.30", "Bakery", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )

    async def upload():
        async with AsyncSession(engine, expire_on_commit=False) as s:
            return await run_import(s, committed_user, data)

    first, second = await asyncio.gather(upload(), upload())
    assert sorted([first.duplicate_file, second.duplicate_file]) == [False, True]
    assert await _total(engine, committed_user) == 1


async def test_two_overlapping_statements_for_one_account_at_once(engine, committed_user):
    """Both files hold the same two identical payments (no references). Whatever the order, the
    account ends with exactly those two rows plus the one line only the second file has."""
    kiosk = "Kartenzahlung Example Kiosk"
    a = valiant_csv([("07.03.26", kiosk, "-4.50"), ("07.03.26", kiosk, "-4.50")])
    b = valiant_csv(
        [("07.03.26", kiosk, "-4.50"), ("07.03.26", kiosk, "-4.50"), ("12.03.26", "Strom", "-60.00")]
    )
    async with AsyncSession(engine, expire_on_commit=False) as s:
        account = Account(user_id=committed_user, name="Main", kind="bank", currency="CHF", iban=IBAN)
        s.add(account)
        await s.commit()
        account_id = account.id

    async def upload(data: bytes, name: str):
        async with AsyncSession(engine, expire_on_commit=False) as s:
            return await run_import(
                s, committed_user, data, name, account_id=account_id, connector_code="valiant_csv"
            )

    reports = await asyncio.gather(upload(a, "a.csv"), upload(b, "b.csv"))
    assert all(r.statements[0].status == "committed" for r in reports)
    assert await _total(engine, committed_user) == 3
    async with AsyncSession(engine) as s:
        keys = (
            (await s.execute(select(Transaction.dedup_key).where(Transaction.account_id == account_id)))
            .scalars()
            .all()
        )
    assert len(set(keys)) == 3


async def test_concurrent_first_imports_for_one_iban_create_one_account(engine, committed_user):
    one = camt(
        [entry("2026-03-05", "-1.00", "A", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    two = camt(
        [entry("2026-03-06", "-2.00", "B", ref="R2")], start="2026-03-01", end="2026-03-31", opening=None
    )

    async def upload(data: bytes, name: str):
        async with AsyncSession(engine, expire_on_commit=False) as s:
            return await run_import(s, committed_user, data, name)

    reports = await asyncio.gather(upload(one, "1.xml"), upload(two, "2.xml"))
    assert all(r.statements[0].status == "committed" for r in reports)
    async with AsyncSession(engine) as s:
        accounts = (
            await s.execute(
                select(func.count()).select_from(Account).where(Account.user_id == committed_user)
            )
        ).scalar_one()
    assert accounts == 1
    assert await _total(engine, committed_user) == 2


@pytest.mark.parametrize("_", [0])
async def test_lock_helpers_are_reentrant_in_one_session(db, user_id, _):
    from app.ingest import batches

    await batches.lock_file(db, user_id, "abc")
    await batches.lock_file(db, user_id, "abc")
    await batches.lock_account(db, str(uuid.uuid4()))


async def test_files_naming_the_same_accounts_in_opposite_order_do_not_deadlock(engine, committed_user):
    from tests.ingest.helpers import OTHER_IBAN, camt_file, stmt

    async with AsyncSession(engine, expire_on_commit=False) as s:
        s.add_all(
            [
                Account(user_id=committed_user, name="A", kind="bank", currency="CHF", iban=IBAN),
                Account(user_id=committed_user, name="B", kind="bank", currency="CHF", iban=OTHER_IBAN),
            ]
        )
        await s.commit()

    def part(iban, ref, day, stmt_id):
        return stmt(
            [entry(day, "-1.00", "X", ref=ref)],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
            iban=iban,
            stmt_id=stmt_id,
        )

    one = camt_file(part(IBAN, "A1", "2026-03-05", "S1"), part(OTHER_IBAN, "B1", "2026-03-06", "S2"))
    two = camt_file(part(OTHER_IBAN, "B2", "2026-03-07", "S3"), part(IBAN, "A2", "2026-03-08", "S4"))

    async def upload(data: bytes, name: str):
        async with AsyncSession(engine, expire_on_commit=False) as s:
            return await run_import(s, committed_user, data, name)

    reports = await asyncio.gather(upload(one, "one.xml"), upload(two, "two.xml"))
    assert all(st.status == "committed" for r in reports for st in r.statements)
    assert await _total(engine, committed_user) == 4


async def test_ai_step_runs_after_the_commit_without_holding_locks(engine, committed_user, monkeypatch):
    from sqlalchemy import text

    from app.services import ai_categorize

    seen = {}

    async def fake_config(db_, uid):
        return ai_categorize.AiConfig(True, "custom", "", "m", "https://ai.example.test", "", "")

    async def fake_batch(db_, uid, txns, custom_rules=None):
        seen["locks"] = (
            await db_.execute(
                text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()")
            )
        ).scalar_one()
        async with AsyncSession(engine) as other:  # another connection sees the committed import
            seen["visible"] = (
                await other.execute(
                    select(func.count()).select_from(Transaction).where(Transaction.user_id == uid)
                )
            ).scalar_one()
        return [], []

    monkeypatch.setattr(ai_categorize, "load_ai_config", fake_config)
    monkeypatch.setattr(ai_categorize, "batch_categorize_with_ai", fake_batch)
    data = camt(
        [entry("2026-03-07", "-3.00", "Zzzqx Unknownplace", ref="R3")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    async with AsyncSession(engine, expire_on_commit=False) as s:
        await run_import(s, committed_user, data, use_ai=True)
    assert seen == {"locks": 0, "visible": 1}
