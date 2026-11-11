"""B.7: statements prove completeness against their balances."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import delete, select

from app.models.account import Account, BalanceObservation
from app.models.ledger import ImportBatch, Transaction
from tests.ingest.helpers import add_pending, camt, entry, rows_of, run_import


def month(start: str, end: str, opening: str, entries, stmt_id: str = "S"):
    return camt(entries, start=start, end=end, opening=opening, stmt_id=stmt_id)


async def _account(db, user_id) -> Account:
    return (await db.execute(select(Account).where(Account.user_id == user_id))).scalar_one()


async def test_internal_sum_mismatch_rejected(db, user_id):
    data = camt(
        [entry("2026-03-10", "-12.30", "Bakery", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening="100.00",
        closing="50.00",  # opening plus lines is 87.70
    )
    report = await run_import(db, user_id, data)
    statement = report.statements[0]
    assert statement.status == "failed"
    assert statement.reconciliation == "mismatch"
    assert statement.reconciliation_diff == Decimal("-37.70")
    assert statement.rows_inserted == 0
    assert (await db.execute(select(Transaction).where(Transaction.user_id == user_id))).first() is None
    assert (await db.execute(select(Account).where(Account.user_id == user_id))).first() is None
    batch = (await db.execute(select(ImportBatch).where(ImportBatch.user_id == user_id))).scalar_one()
    assert batch.status == "failed" and batch.reconciliation == "mismatch"


async def test_first_statement_sets_the_opening_balance(db, user_id):
    await run_import(
        db,
        user_id,
        month("2026-03-01", "2026-03-31", "500.00", [entry("2026-03-05", "-10.00", "A", ref="R1")]),
    )
    account = await _account(db, user_id)
    assert account.opening_balance == Decimal("500.00")
    assert account.opening_balance_date == date(2026, 3, 1)


async def test_continuity_balanced_sets_reconciled_through(db, user_id):
    march = month("2026-03-01", "2026-03-31", "500.00", [entry("2026-03-05", "-10.00", "A", ref="R1")])
    april = month("2026-04-01", "2026-04-30", "490.00", [entry("2026-04-05", "-20.00", "B", ref="R2")], "S2")
    first = await run_import(db, user_id, march, "march.xml")
    second = await run_import(db, user_id, april, "april.xml")
    assert first.statements[0].reconciliation == "unverified"  # nothing independent yet
    assert second.statements[0].reconciliation == "balanced"
    batches = (await db.execute(select(ImportBatch).order_by(ImportBatch.period_end))).scalars().all()
    assert [b.reconciliation for b in batches] == [
        "balanced",
        "balanced",
    ]  # the second one verified the first
    assert (await _account(db, user_id)).reconciled_through == date(2026, 4, 30)
    observations = (await db.execute(select(BalanceObservation))).scalars().all()
    assert {o.source for o in observations} == {"statement_open", "statement_close"}
    assert all(o.difference == 0 for o in observations)


async def test_gap_detected(db, user_id):
    march = month("2026-03-01", "2026-03-31", "500.00", [entry("2026-03-05", "-10.00", "A", ref="R1")])
    june = month("2026-06-01", "2026-06-30", "300.00", [entry("2026-06-05", "-20.00", "C", ref="R3")], "S3")
    await run_import(db, user_id, march, "march.xml")
    stale = await add_pending(db, user_id, (await _account(db, user_id)).id, date(2026, 6, 2), "-99.00")
    report = await run_import(db, user_id, june, "june.xml")
    await db.refresh(stale)
    assert stale.status == "pending"  # a statement that does not connect never voids anything
    statement = report.statements[0]
    assert statement.reconciliation == "gap"
    assert statement.status == "committed" and statement.rows_inserted == 1  # lines are kept
    assert statement.needs_review
    # March alone is unverified: an unrelated statement elsewhere in time confirms nothing
    assert (await _account(db, user_id)).reconciled_through is None
    from app.services import review

    queue = await review.get_queue(db, user_id)
    assert any(i.reason == "statement_gap" for i in queue.items)


async def test_a_late_missing_statement_closes_the_gap(db, user_id):
    march = month("2026-03-01", "2026-03-31", "500.00", [entry("2026-03-05", "-10.00", "A", ref="R1")])
    may = month("2026-05-01", "2026-05-31", "460.00", [entry("2026-05-05", "-30.00", "C", ref="R3")], "S3")
    april = month("2026-04-01", "2026-04-30", "490.00", [entry("2026-04-05", "-30.00", "B", ref="R2")], "S2")
    await run_import(db, user_id, march, "march.xml")
    gap = await run_import(db, user_id, may, "may.xml")
    assert gap.statements[0].reconciliation == "gap"
    filled = await run_import(db, user_id, april, "april.xml")
    assert filled.statements[0].reconciliation == "balanced"
    batches = (await db.execute(select(ImportBatch).order_by(ImportBatch.period_end))).scalars().all()
    assert [b.reconciliation for b in batches] == ["balanced", "balanced", "balanced"]  # the old gap healed
    assert (await _account(db, user_id)).reconciled_through == date(2026, 5, 31)


async def test_statement_imported_before_its_predecessor(db, user_id):
    march = month("2026-03-01", "2026-03-31", "500.00", [entry("2026-03-05", "-10.00", "A", ref="R1")])
    april = month("2026-04-01", "2026-04-30", "490.00", [entry("2026-04-05", "-20.00", "B", ref="R2")], "S2")
    await run_import(db, user_id, april, "april.xml")
    report = await run_import(db, user_id, march, "march.xml")
    account = await _account(db, user_id)
    assert account.opening_balance == Decimal("500.00")  # moved back to the earlier statement
    assert report.statements[0].reconciliation == "balanced"
    assert account.reconciled_through == date(2026, 4, 30)


async def test_ledger_diff_after_manual_delete(db, user_id):
    march = month(
        "2026-03-01",
        "2026-03-31",
        "500.00",
        [entry("2026-03-05", "-12.30", "A", ref="R1"), entry("2026-03-06", "-1.00", "B", ref="R2")],
    )
    april = month("2026-04-01", "2026-04-30", "486.70", [entry("2026-04-05", "-20.00", "C", ref="R3")], "S2")
    await run_import(db, user_id, march, "march.xml")
    account = await _account(db, user_id)
    await db.execute(
        delete(Transaction).where(Transaction.account_id == account.id, Transaction.external_ref == "R1")
    )
    report = await run_import(db, user_id, april, "april.xml")
    statement = report.statements[0]
    assert statement.reconciliation == "mismatch"
    assert statement.reconciliation_diff == Decimal("-12.30")
    assert statement.voided == 0
    march_batch = (
        await db.execute(select(ImportBatch).where(ImportBatch.period_end == date(2026, 3, 31)))
    ).scalar_one()
    assert (
        march_batch.reconciliation == "mismatch"
    )  # re-evaluated: the old statement no longer adds up either
    assert (await _account(db, user_id)).reconciled_through is None
    assert len(await rows_of(db, account.id)) == 2
