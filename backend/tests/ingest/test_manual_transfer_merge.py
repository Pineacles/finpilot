"""A statement that shows a manually booked transfer merges into the leg instead of adding a row."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import func, select

from app.models.ledger import Transaction
from app.services import transfers
from tests.ingest.helpers import IBAN, camt, entry, make_account, run_import


async def _rows(db, account_id):
    result = await db.execute(
        select(Transaction).where(Transaction.account_id == account_id).order_by(Transaction.amount)
    )
    return result.scalars().all()


async def test_statement_merges_into_a_manual_transfer_leg(db, user_id):
    main = await make_account(db, user_id, name="Main", iban=IBAN)
    savings = await make_account(db, user_id, name="Savings", iban=None)
    await db.commit()
    made = await transfers.create_transfer(
        db,
        user_id,
        transfers.TransferInput(main.id, savings.id, Decimal("200.00"), dt.date(2026, 3, 10), None),
        "key-1",
    )
    await db.commit()
    leg_ref = made.out_leg.external_ref
    data = camt(
        [
            entry("2026-03-12", "-200.00", "Transfer to savings", ref="BANK-REF-1"),
            entry("2026-03-13", "-12.00", "Coffee shop", ref="BANK-REF-2"),
        ],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    await run_import(db, user_id, data)
    rows = await _rows(db, main.id)
    assert [r.amount for r in rows] == [Decimal("-200.00"), Decimal("-12.00")]  # no second -200 row
    leg = rows[0]
    assert leg.id == made.out_leg.id and leg.kind == "transfer" and leg.source == "manual"
    assert leg.booking_date == dt.date(2026, 3, 12)  # the bank's facts now stand
    assert leg.external_ref == leg_ref  # the transfer's own key survives (undo, idempotency)
    assert leg.source_refs and "BANK-REF-1" in leg.source_refs.values()
    # the same statement again changes nothing
    await run_import(db, user_id, data, name="again.xml")
    count = (
        await db.execute(
            select(func.count()).select_from(Transaction).where(Transaction.account_id == main.id)
        )
    ).scalar_one()
    assert count == 2


async def test_a_far_or_different_amount_is_not_merged(db, user_id):
    main = await make_account(db, user_id, name="Main", iban=IBAN)
    savings = await make_account(db, user_id, name="Savings", iban=None)
    await db.commit()
    await transfers.create_transfer(
        db,
        user_id,
        transfers.TransferInput(main.id, savings.id, Decimal("200.00"), dt.date(2026, 3, 1), None),
        None,
    )
    await db.commit()
    data = camt(
        [
            entry("2026-03-12", "-200.00", "Rent deposit", ref="R1"),  # 11 days later: another payment
            entry("2026-03-02", "-199.00", "Something else", ref="R2"),  # other amount
        ],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    await run_import(db, user_id, data)
    assert len(await _rows(db, main.id)) == 3
