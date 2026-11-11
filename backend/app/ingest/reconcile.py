"""Statement reconciliation (plan B.7): prove an import is complete against the balances.

Three checks, in this order:

1. Internal: `opening + sum(lines) == closing`. A statement that fails is rejected before
   anything is written (`check_internal`): the file or the parser is wrong.
2. Continuity: the previous committed statement's closing balance must be this one's opening
   balance when they touch (`gap` otherwise: a statement is missing). Overlapping statements
   cannot be compared by balances; the ledger check decides for them.
3. Ledger: after the lines are written, `opening_balance + sum(booked rows up to period_end)` of
   the account must equal the closing balance (`mismatch` with the difference otherwise, for
   example after a row was deleted by hand).

A statement is `balanced` only when all three hold AND something independent confirms it (see
`evaluate`: a continuous neighbour or a manual anchor, never an unrelated statement elsewhere in
time). A mismatch the user accepted (`ImportBatch.adjustment_amount`) is added to the ledger side of
this and every later statement; ledger rows are never changed by it. Statements without balances (CSV, PDF) are
`not_applicable`: they can never void pending rows, and bill coverage (B.6, a later package)
is their completeness check. Statuses of committed statements are re-evaluated after every
import (`refresh_chain`), so a late earlier statement turns an old `gap` into `balanced`.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import BANK_POLICY, MatchPolicy, ParsedStatement
from app.core import clock
from app.core.money import ZERO, money_sum
from app.ingest import batches, expire
from app.models.account import Account, BalanceObservation
from app.models.enums import ObservationSource, OpeningBalanceSource, Reconciliation
from app.models.ledger import ImportBatch, Transaction

ONE_DAY = dt.timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Span:
    """The facts of a statement the checks need (from a parsed statement or a stored batch)."""

    batch_id: str | None
    period_start: dt.date | None
    period_end: dt.date | None
    opening: Decimal | None
    closing: Decimal | None

    @property
    def has_balances(self) -> bool:
        return (
            self.opening is not None
            and self.closing is not None
            and self.period_start is not None
            and self.period_end is not None
        )

    @classmethod
    def of_statement(cls, statement: ParsedStatement) -> Span:
        return cls(
            None,
            statement.period_start,
            statement.period_end,
            statement.opening_balance,
            statement.closing_balance,
        )

    @classmethod
    def of_batch(cls, batch: ImportBatch) -> Span:
        return cls(
            batch.id, batch.period_start, batch.period_end, batch.opening_balance, batch.closing_balance
        )


@dataclass(frozen=True, slots=True)
class Check:
    status: str  # a `Reconciliation` value
    diff: Decimal | None = None
    reason: str | None = None  # review text, never an amount

    @property
    def balanced(self) -> bool:
        return self.status == Reconciliation.BALANCED.value


NOT_APPLICABLE = Check(Reconciliation.NOT_APPLICABLE.value)
GAP_REASON = "A statement before this one is missing or does not match"
MISMATCH_REASON = (
    "The ledger does not add up to the statement's closing balance (a row is missing, extra or edited)"
)


def check_internal(statement: ParsedStatement) -> Check:
    """B.7.1: `opening + sum(lines) == closing`. `not_applicable` without both balances."""
    if statement.opening_balance is None or statement.closing_balance is None:
        return NOT_APPLICABLE
    diff = statement.closing_balance - (
        statement.opening_balance + money_sum(ln.amount for ln in statement.lines)
    )
    if diff != 0:
        return Check(
            Reconciliation.MISMATCH.value,
            diff,
            "The statement does not add up: opening balance plus its lines differs from the closing balance",
        )
    return Check(Reconciliation.BALANCED.value)


async def _booked_before(db: AsyncSession, account: Account, day: dt.date) -> Decimal:
    """Sum of booked rows with a booking date before `day` (no opening balance)."""
    total = (
        await db.execute(
            select(func.coalesce(func.sum(Transaction.amount), 0)).where(
                Transaction.account_id == account.id,
                Transaction.user_id == account.user_id,
                Transaction.status == "booked",
                Transaction.booking_date < day,
            )
        )
    ).scalar_one()
    return Decimal(total)


async def statements_with_balances(
    db: AsyncSession, account_id: str, exclude_id: str | None = None
) -> list[Span]:
    return [
        Span.of_batch(b)
        for b in await batches.committed_batches(db, account_id)
        if b.id != exclude_id and Span.of_batch(b).has_balances
    ]


def has_manual_anchor(account: Account) -> bool:
    """A person set the opening balance (or nothing says a statement did): it is never overwritten."""
    return (
        account.opening_balance is not None
        and account.opening_balance_source != OpeningBalanceSource.DERIVED.value
    )


async def reanchor(db: AsyncSession, account: Account, current: Span | None) -> bool:
    """Keep a derived `opening_balance` equal to "the balance before the first known booked transaction".

    The earliest statement with balances says what the balance was on its `period_start`; the
    anchor is that opening balance minus every booked row dated before that day (rows from another
    source, an earlier CSV, a manual entry). It is recomputed whenever rows or statements arrive,
    so the booked balance is right in any import order. Whether an anchor may be replaced is decided
    by `opening_balance_source`, never by dates: a `manual` anchor is kept and the statements are
    checked against it (a contradiction shows as `mismatch` with the difference).
    Returns True when a manual anchor was kept.
    """
    if has_manual_anchor(account):
        return True
    spans = await statements_with_balances(db, account.id, current.batch_id if current else None)
    if current is not None and current.has_balances:
        spans.append(current)
    if not spans:
        return False
    earliest = min(spans, key=lambda s: (s.period_start or dt.date.max, s.period_end or dt.date.max))
    assert earliest.period_start is not None
    assert earliest.opening is not None
    account.opening_balance = earliest.opening - await _booked_before(db, account, earliest.period_start)
    account.opening_balance_date = earliest.period_start
    account.opening_balance_source = OpeningBalanceSource.DERIVED.value
    await db.flush()
    return False


async def booked_balance(db: AsyncSession, account: Account, as_of: dt.date) -> Decimal:
    """`opening_balance + sum(booked amounts booked on or before as_of)` (A.2)."""
    total = (
        await db.execute(
            select(func.coalesce(func.sum(Transaction.amount), 0)).where(
                Transaction.account_id == account.id,
                Transaction.user_id == account.user_id,
                Transaction.status == "booked",
                Transaction.booking_date <= as_of,
            )
        )
    ).scalar_one()
    return (account.opening_balance or ZERO) + Decimal(total)


async def _predecessor(db: AsyncSession, account_id: str, span: Span) -> ImportBatch | None:
    """The committed statement with balances that ends closest before this one ends."""
    assert span.period_end is not None
    earlier = [
        b
        for b in await batches.committed_batches(db, account_id)
        if b.id != span.batch_id
        and b.opening_balance is not None
        and b.closing_balance is not None
        and b.period_end is not None
        and b.period_end < span.period_end
    ]
    return max(
        earlier, key=lambda b: (b.period_end or dt.date.min, b.period_start or dt.date.min), default=None
    )


async def check_continuity(db: AsyncSession, account_id: str, span: Span) -> Check:
    """B.7.2: when the previous statement ends before this one starts, the days touch and its closing
    balance is this opening balance (`gap` otherwise). Overlapping statements cannot be compared
    by balances; the ledger check decides for them. A statement's status never depends on later
    ones: when a later statement does not fit, that later one becomes the `gap`."""
    if not span.has_balances:
        return NOT_APPLICABLE
    assert span.period_start is not None
    previous = await _predecessor(db, account_id, span)
    if previous is not None and previous.period_end is not None and previous.period_end < span.period_start:
        touching = span.period_start - previous.period_end <= ONE_DAY
        if not touching or previous.closing_balance != span.opening:
            return Check(Reconciliation.GAP.value, None, GAP_REASON)
    return Check(Reconciliation.BALANCED.value)


async def adjustments_through(db: AsyncSession, account_id: str, day: dt.date) -> Decimal:
    """Sum of the accepted differences of the account's statements ending on or before `day`."""
    return sum(
        (
            b.adjustment_amount
            for b in await batches.committed_batches(db, account_id)
            if b.adjustment_amount is not None and b.period_end is not None and b.period_end <= day
        ),
        ZERO,
    )


async def check_ledger(db: AsyncSession, account: Account, span: Span) -> Check:
    """B.7.3: the ledger's booked balance as of `period_end` equals the closing balance."""
    if not span.has_balances:
        return NOT_APPLICABLE
    assert span.period_end is not None
    assert span.closing is not None
    ledger = await booked_balance(db, account, span.period_end)
    ledger += await adjustments_through(db, account.id, span.period_end)
    diff = span.closing - ledger
    if diff != 0:
        return Check(Reconciliation.MISMATCH.value, diff, MISMATCH_REASON)
    return Check(Reconciliation.BALANCED.value)


async def _successor(db: AsyncSession, account_id: str, span: Span) -> ImportBatch | None:
    """The committed statement with balances that ends closest after this one ends."""
    assert span.period_end is not None
    later = [
        b
        for b in await batches.committed_batches(db, account_id)
        if b.id != span.batch_id
        and b.opening_balance is not None
        and b.closing_balance is not None
        and b.period_start is not None
        and b.period_end is not None
        and b.period_end > span.period_end
    ]
    return min(
        later, key=lambda b: (b.period_end or dt.date.max, b.period_start or dt.date.max), default=None
    )


async def is_confirmed(db: AsyncSession, account: Account, span: Span, *, manual_anchor: bool) -> bool:
    """Does anything independent of this statement's own sums confirm it? One of:

    - a manual anchor (a person's balance, checked against the statement);
    - a continuous predecessor: it ends the day this one starts or the day before, and its closing
      balance is this opening balance;
    - a continuous successor: it starts the day this one ends or the day after, and opens with this
      closing balance.

    An unrelated statement elsewhere in time confirms nothing."""
    if manual_anchor:
        return True
    assert span.period_start is not None
    assert span.period_end is not None
    previous = await _predecessor(db, account.id, span)
    if (
        previous is not None
        and previous.period_end is not None
        and previous.period_end <= span.period_start
        and span.period_start - previous.period_end <= ONE_DAY
        and previous.closing_balance == span.opening
    ):
        return True
    following = await _successor(db, account.id, span)
    return bool(
        following is not None
        and following.period_start is not None
        and following.period_start >= span.period_end
        and following.period_start - span.period_end <= ONE_DAY
        and following.opening_balance == span.closing
    )


async def evaluate(db: AsyncSession, account: Account, span: Span, *, manual_anchor: bool) -> Check:
    """Continuity first (`gap`), then the ledger (`mismatch`). `balanced` needs both AND confirmation
    (`is_confirmed`). Without it the ledger check only repeats the statement's own sums, so the
    result is `unverified`, which never voids pending rows. Depends only on the committed
    statements and ledger rows, never on the order they arrived in."""
    if not span.has_balances:
        return NOT_APPLICABLE
    continuity = await check_continuity(db, account.id, span)
    if not continuity.balanced:
        return continuity
    ledger = await check_ledger(db, account, span)
    if ledger.balanced and not await is_confirmed(db, account, span, manual_anchor=manual_anchor):
        return Check(Reconciliation.UNVERIFIED.value, None, None)
    return ledger


@dataclass(frozen=True, slots=True)
class Refresh:
    chain_end: dt.date | None
    voided: dict[str, int]  # batch id -> pending rows its statement authority voided in this refresh


def _policy_of(connector_code: str) -> MatchPolicy:
    """The match policy of a batch's connector (statement authority needs its window)."""
    from app.connectors import registry
    from app.connectors.base import ParseError
    from app.core.config import settings

    try:
        return registry.get_statement_connector(connector_code, settings).MATCH_POLICY
    except ParseError:
        return BANK_POLICY


async def refresh_detailed(db: AsyncSession, account: Account) -> Refresh:
    """B.7.4: re-evaluate the committed statements with balances, then set
    `accounts.reconciled_through` to the end of the balanced chain from the first statement.

    A statement that turns `balanced` here (it was `unverified`, `gap` or `mismatch` before, or it is
    new) gets statement authority applied now: unmatched pending rows of its period are voided
    (B.3.7). Callers hold the account lock."""
    manual = await reanchor(db, account, None)
    ordered = await batches.committed_batches(db, account.id)
    chain_end: dt.date | None = None
    broken = False
    voided: dict[str, int] = {}
    for batch in ordered:
        span = Span.of_batch(batch)
        if not span.has_balances:
            continue
        was_balanced = batch.reconciliation == Reconciliation.BALANCED.value
        result = await evaluate(db, account, span, manual_anchor=manual)
        batch.reconciliation = result.status
        batch.reconciliation_diff = result.diff
        assert span.period_start is not None
        assert span.period_end is not None
        if result.balanced and not was_balanced:
            voided[batch.id] = await expire.apply_statement_authority(
                db,
                user_id=account.user_id,
                account_id=account.id,
                period_start=span.period_start,
                period_end=span.period_end,
                policy=_policy_of(batch.connector),
                balanced=True,
            )
        if broken or not result.balanced:
            broken = True
            continue
        if chain_end is not None and span.period_start > chain_end + ONE_DAY:
            broken = True
            continue
        chain_end = max(chain_end, span.period_end) if chain_end else span.period_end
    account.reconciled_through = chain_end
    await db.flush()
    return Refresh(chain_end, voided)


async def refresh_chain(db: AsyncSession, account: Account) -> dt.date | None:
    """`refresh_detailed` for callers that only want the end of the balanced chain."""
    return (await refresh_detailed(db, account)).chain_end


async def lock_accounts(db: AsyncSession, account_ids: Iterable[str]) -> None:
    """Take the advisory lock of every account AND of the accounts linked to it by card settlement
    (a bill on the bank account and its card), in sorted order: the one order all writers use."""
    from app.ingest import settle

    await settle.lock_with_linked(db, account_ids)


async def refresh_accounts(db: AsyncSession, user_id: str, account_ids: Iterable[str]) -> None:
    """Re-read each account (the locks are held by the caller) and refresh its chain, linked
    accounts included. Used after a ledger row changes outside an import."""
    from app.ingest import settle

    ids = set(account_ids)
    for account_id in sorted(ids | await settle.linked_account_ids(db, ids)):
        account = await db.get(Account, account_id, populate_existing=True)
        if account is not None and account.user_id == user_id:
            await refresh_chain(db, account)


async def record_observations(db: AsyncSession, account: Account, batch: ImportBatch, span: Span) -> None:
    """Write the statement's balances as observations (checks, never the ledger)."""
    if not span.has_balances:
        return
    assert span.period_start is not None
    assert span.period_end is not None
    assert span.opening is not None
    assert span.closing is not None
    tz = clock.app_tz()
    opened_at = dt.datetime.combine(span.period_start, dt.time.min, tzinfo=tz)
    closed_at = dt.datetime.combine(span.period_end, dt.time(23, 59, 59), tzinfo=tz)
    before = await booked_balance(db, account, span.period_start - ONE_DAY)
    after = await booked_balance(db, account, span.period_end)
    for source, moment, balance, ledger in (
        (ObservationSource.STATEMENT_OPEN, opened_at, span.opening, before),
        (ObservationSource.STATEMENT_CLOSE, closed_at, span.closing, after),
    ):
        db.add(
            BalanceObservation(
                user_id=account.user_id,
                account_id=account.id,
                observed_at=moment,
                balance=balance,
                source=source.value,
                import_batch_id=batch.id,
                ledger_balance=ledger,
                difference=balance - ledger,
            )
        )
    await db.flush()
