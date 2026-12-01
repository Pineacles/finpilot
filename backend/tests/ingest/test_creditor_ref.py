"""The camt creditor reference is stored on import and can be filled in afterwards from the stored file,
touching nothing else. Synthetic data only."""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.cli import backfill as backfill_cli
from app.cli.context import Context
from app.ingest.apply import CREDITOR_REF
from app.models.ledger import Transaction
from app.services import creditor_backfill
from tests.ingest.helpers import camt, entry, make_account, rows_of, run_import

QRR = "000000000011075681109894787"


def file(day: str = "2026-03-06") -> bytes:
    return camt(
        [
            entry(day, "-100.00", "Viseca Payment Services", ref="P1", iban="CH5604835012345678009", qrr=QRR),
            entry("2026-03-07", "-5.00", "Zahlung - Example Shop - 07.03.2026 10:00", ref="X1"),
        ],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )


async def test_the_reference_is_stored_with_the_row(db, user_id):
    bank = await make_account(db, user_id)
    await run_import(db, user_id, file(), account_id=bank.id)
    rows = {r.amount: r for r in await rows_of(db, bank.id)}
    assert rows[Decimal("-100.00")].source_refs == {CREDITOR_REF: QRR}
    assert rows[Decimal("-5.00")].source_refs == {}


async def _old_import(db, user_id):
    """A row as it was imported before the reference was read, and then edited by the owner."""
    bank = await make_account(db, user_id)
    await run_import(db, user_id, file(), account_id=bank.id)
    row = next(r for r in await rows_of(db, bank.id) if r.amount == Decimal("-100.00"))
    row.source_refs = {}
    row.notes, row.description, row.date = "kept", "edited text", date(2026, 3, 9)
    await db.flush()
    return bank, row


async def test_backfill_dry_run_counts_and_changes_nothing(db, user_id):
    _, row = await _old_import(db, user_id)
    result = await creditor_backfill.backfill_creditor_refs(db, user_id, apply=False)
    assert (result.lines_with_reference, result.rows_filled, result.rows_already_set) == (1, 1, 0)
    assert (await db.get(Transaction, row.id, populate_existing=True)).source_refs == {}


async def test_backfill_fills_only_the_reference_and_is_repeatable(db, user_id):
    _, row = await _old_import(db, user_id)
    before = {
        c: getattr(row, c)
        for c in ("amount", "date", "description", "notes", "kind", "category_id", "merchant")
    }
    result = await creditor_backfill.backfill_creditor_refs(db, user_id, apply=True)
    assert result.rows_filled == 1
    fresh = await db.get(Transaction, row.id, populate_existing=True)
    assert fresh.source_refs == {CREDITOR_REF: QRR}
    assert {c: getattr(fresh, c) for c in before} == before
    again = await creditor_backfill.backfill_creditor_refs(db, user_id, apply=True)
    assert (again.rows_filled, again.rows_already_set) == (0, 1)


async def test_backfill_command_reports_a_dry_run_then_applies(db, user_id):
    from tests.fixtures.users import ensure_user

    user = await ensure_user(db, user_id)
    await _old_import(db, user_id)
    out = io.StringIO()
    ctx = Context(db=db, out=out)
    args = backfill_cli.argparse.Namespace(email=user.email, apply=False)
    assert await backfill_cli.backfill_creditor_refs(ctx, args) == 0
    assert "would fill 1 rows" in out.getvalue() and "Dry run" in out.getvalue()
    args.apply = True
    await backfill_cli.backfill_creditor_refs(ctx, args)
    assert "filled 1 rows" in out.getvalue()
    assert (
        (await db.execute(select(Transaction).where(Transaction.source_refs.has_key(CREDITOR_REF))))
        .scalars()
        .all()
    )
