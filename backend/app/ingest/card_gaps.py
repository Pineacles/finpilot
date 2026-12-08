"""Placeholder rows for the months of a card that no uploaded bill covers (bills cards, plan 4.6).

A card whose purchases come from uploaded Viseca bills knows its balance only on the days a bill
states it. Between two bills, before the first and after the last, the spending is unknown. Without
anything standing for it, pairing the card with the bank account that pays it would move net worth:
every bank payment would book a credit on a card that has no purchases. So every such period gets
derived rows (`source = derived`, `kind = adjustment`, merchant "Card spending not itemised"). An
adjustment is no spending and no income (`stats.counts_in_flow`), but it moves the balance, so:

- **per payment**: each payment credit outside a bill's period (a stand-in for a bank debit, or a
  real credit) gets a debit on the same day and in the same status. Between and before the bills
  it is the whole amount: the pair cancels and the gap row below does the rest. After the last
  bill, and for a card with no bill at all, the payment first pays what the ledger says is owed
  (the last bill's closing balance, purchases known since): only the part beyond that gets a
  debit, because only that part paid for spending no line shows. So paying the bill brings the
  card's debt down on the day the bank books it, not when the next bill is uploaded.
- **per gap**: where a bill's opening balance is known and the ledger before it does not reach it
  (the periods between two bills, or before the first when the card has an opening balance), one
  booked row on the day before the bill puts the ledger on the bill's opening balance. Together with
  the bill's own lines the booked ledger then equals each bill's closing balance, so the statement
  checks in `reconcile` pass.

An uploaded bill takes over its own period: rows of that period are real, and these rows are
recomputed from the bills, the payments and the ledger on every change (`recompute`, also called by
`settle.refresh_card`), so import order never matters. Rows are matched by `external_ref` and
updated in place; ones that are no longer needed are deleted.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO
from app.ingest import batches
from app.models.account import Account
from app.models.ledger import Transaction

SOURCE = "derived"
PAYMENT_PREFIX = "gap:"
FILL_PREFIX = "gapfill:"
MERCHANT = "Card spending not itemised"
BILL_CONNECTOR = "viseca_pdf"
ONE_DAY = dt.timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Want:
    """A placeholder row that should exist."""

    status: str
    date: dt.date
    booking_date: dt.date | None
    amount: Decimal


@dataclass(frozen=True, slots=True)
class Span:
    batch_id: str
    start: dt.date
    end: dt.date
    opening: Decimal  # balance (negative = owed) at the end of the day before `start`
    closing: Decimal


async def _spans(db: AsyncSession, card_id: str) -> list[Span]:
    out = [
        Span(b.id, b.period_start, b.period_end, b.opening_balance, b.closing_balance)
        for b in await batches.committed_batches(db, card_id)
        if b.connector == BILL_CONNECTOR
        and b.period_start is not None
        and b.period_end is not None
        and b.opening_balance is not None
        and b.closing_balance is not None
    ]
    return sorted(out, key=lambda s: (s.end, s.start))


async def known_bill_totals(db: AsyncSession, card_id: str) -> list[tuple[dt.date, Decimal]]:
    """`(date, amount owed)` that the uploaded bills state: each bill's closing balance on its date and
    its opening balance (the previous bill's total) on the day before it starts."""
    totals: list[tuple[dt.date, Decimal]] = []
    for span in await _spans(db, card_id):
        totals.append((span.end, -span.closing))
        totals.append((span.start - ONE_DAY, -span.opening))
    return totals


def _day(row: Transaction) -> dt.date:
    return row.booking_date or row.date


async def recompute(db: AsyncSession, user_id: str, card: Account) -> None:
    """Bring the placeholder rows of `card` in line with its bills, payments and ledger."""
    spans = await _spans(db, card.id)
    rows = list(
        (
            await db.execute(
                select(Transaction).where(
                    Transaction.user_id == user_id,
                    Transaction.account_id == card.id,
                    Transaction.status != "void",
                )
            )
        )
        .scalars()
        .all()
    )
    mine = {
        r.external_ref: r
        for r in rows
        if r.source == SOURCE and (r.external_ref or "").startswith((PAYMENT_PREFIX, FILL_PREFIX))
    }
    others = [r for r in rows if r.external_ref not in mine or r.source != SOURCE]

    def covered(day: dt.date) -> bool:
        return any(s.start <= day <= s.end for s in spans)

    last_end = max((s.end for s in spans), default=None)
    desired: dict[str, Want] = {}
    payments = sorted(
        (r for r in others if r.kind == "settlement" and r.amount > ZERO and not covered(_day(r))),
        key=lambda r: (_day(r), str(r.id)),
    )
    # After the last bill the balance is known on its last day (its closing balance); with no bill
    # at all it is the card's opening balance. From there: the other lines since, and the payments
    # already looked at, less what their placeholders took off again.
    start = spans[-1].closing if spans else (card.opening_balance or ZERO)
    payment_ids = {id(r) for r in payments}
    paid_since = ZERO
    for leg in payments:
        day = _day(leg)
        unknown = leg.amount
        if last_end is None or day > last_end:
            # The payment pays what the ledger says is owed, and only what goes beyond it paid for
            # spending no line shows yet.
            since = sum(
                (
                    r.amount
                    for r in others
                    if id(r) not in payment_ids
                    and _day(r) <= day
                    and (last_end is None or _day(r) > last_end)
                ),
                ZERO,
            )
            owed = max(-(start + since + paid_since), ZERO)
            unknown = max(leg.amount - owed, ZERO)
            paid_since += leg.amount - unknown
        if unknown > ZERO:
            desired[f"{PAYMENT_PREFIX}{leg.id}"] = Want(
                leg.status, day, day if leg.status == "booked" else None, -unknown
            )

    booked: list[tuple[dt.date, Decimal]] = [(_day(r), r.amount) for r in others if r.status == "booked"]
    booked += [(w.date, w.amount) for w in desired.values() if w.status == "booked"]
    previous_end: dt.date | None = None
    carried = ZERO
    for index, span in enumerate(spans):
        before = span.start - ONE_DAY
        anchored = index > 0 or card.opening_balance is not None
        touching = previous_end is not None and before <= previous_end
        if anchored and not touching:
            ledger = (
                (card.opening_balance or ZERO) + carried + sum((a for d, a in booked if d <= before), ZERO)
            )
            missing = span.opening - ledger
            if missing != ZERO:
                desired[f"{FILL_PREFIX}{span.batch_id}"] = Want("booked", before, before, missing)
                carried += missing
        previous_end = span.end

    for ref, wanted in desired.items():
        row = mine.get(ref)
        if row is None:
            row = Transaction(
                user_id=user_id,
                account_id=card.id,
                source=SOURCE,
                external_ref=ref,
                kind="adjustment",
                currency=card.currency,
                merchant=MERCHANT,
                description=MERCHANT,
            )
            db.add(row)
        row.status = wanted.status
        row.date = wanted.date
        row.booking_date = wanted.booking_date
        row.amount = wanted.amount
        row.pending_expires_at = None
        row.category_id = None
        row.category_source = None
    for old_ref, old in mine.items():
        if old_ref not in desired:
            await db.delete(old)
    await db.flush()
