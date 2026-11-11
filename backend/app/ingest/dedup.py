"""Split statement lines into new and already known (plan B.2 step 3), ledger-aware.

Lines with a source reference are known when `(account, source, external_ref)` exists.

Lines without one are known when their `dedup_key` exists on the account. `normalize_lines`
numbers identical lines per statement (occurrence 0, 1, ...); this layer aligns that numbering
with the ledger so overlapping statements reproduce the same keys for the same real payments:

1. Positional alignment. For one identity tuple (booking date, value date, amount, description)
   the statement's n-th line is the ledger's n-th key. A second export of the same days
   reproduces keys 0..k-1 (all known); a genuinely new identical payment is the next occurrence.
   Example: statement A holds one of two identical payments, statement B holds both: B's first
   line is A's row, B's second is new.
2. Handoff. When this statement is the exact continuation of a committed statement P (same
   account, `P.closing_balance == opening_balance` and `P.period_end <= period_start`), nothing
   of P can be in this statement: the opening balance already contains it. Keys of identical
   tuples that came from P or earlier batches are skipped, so a payment on the boundary day that
   the first statement ended before and this one begins with is a new row, not a duplicate.

Remaining limit: a boundary-day payment cannot be told from a repeat when the statements overlap
without balance proof (CSV exports have no balances) or when the later statement is imported
before the earlier one. Reconciliation (`reconcile.py`) still shows the difference as a
mismatch for the statement with balances.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date
from itertools import islice

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import ParsedStatement
from app.ingest import batches
from app.ingest.normalize import NormalizedLine, dedup_key
from app.models.account import Account
from app.models.ledger import Transaction

_CHUNK = 5000
_Identity = tuple[date | None, date | None, str, str]


@dataclass(frozen=True, slots=True)
class KnownSplit:
    new: tuple[NormalizedLine, ...]
    duplicates: tuple[NormalizedLine, ...]


def _chunks(values: Sequence[str]) -> Iterator[list[str]]:
    it = iter(values)
    while chunk := list(islice(it, _CHUNK)):
        yield chunk


async def _known_refs(db: AsyncSession, account: Account, source: str, refs: list[str]) -> set[str]:
    found: set[str] = set()
    for chunk in _chunks(refs):
        rows = await db.execute(
            select(Transaction.external_ref).where(
                Transaction.user_id == account.user_id,
                Transaction.account_id == account.id,
                Transaction.source == source,
                Transaction.external_ref.in_(chunk),
            )
        )
        found.update(r for r in rows.scalars() if r is not None)
    return found


async def _known_keys(db: AsyncSession, account: Account, days: set[date]) -> dict[str, str | None]:
    """`dedup_key -> import_batch_id` of every keyed row of the account booked on these days."""
    if not days:
        return {}
    rows = await db.execute(
        select(Transaction.dedup_key, Transaction.import_batch_id).where(
            Transaction.user_id == account.user_id,
            Transaction.account_id == account.id,
            Transaction.dedup_key.is_not(None),
            Transaction.booking_date.in_(sorted(days)),
        )
    )
    return {k: b for k, b in rows.all() if k is not None}


async def prior_batch_ids(db: AsyncSession, account: Account, statement: ParsedStatement) -> set[str]:
    """Batches proven to end before this statement begins (the handoff rule), else none."""
    opening = statement.opening_balance
    start = statement.period_start
    if opening is None or start is None:
        return set()
    committed = await batches.committed_batches(db, account.id)
    predecessors = [
        b
        for b in committed
        if b.closing_balance is not None
        and b.closing_balance == opening
        and b.period_end is not None
        and b.period_end <= start
    ]
    if not predecessors:
        return set()
    cutoff = max(b.period_end for b in predecessors if b.period_end is not None)
    return {b.id for b in committed if b.period_end is not None and b.period_end <= cutoff}


def _key(account_id: str, line: NormalizedLine, occurrence: int) -> str:
    return dedup_key(
        account_id, line.booking_date, line.value_date, line.amount, line.description, occurrence
    )


def _handoff_base(
    account_id: str, line: NormalizedLine, known: dict[str, str | None], prior: set[str]
) -> int:
    """How many consecutive keys of this tuple already belong to earlier, non-overlapping batches."""
    base = 0
    while True:
        batch_id = known.get(_key(account_id, line, base))
        if batch_id is None or batch_id not in prior:
            return base
        base += 1


async def split_known(
    db: AsyncSession,
    account: Account,
    source: str,
    lines: Sequence[NormalizedLine],
    statement: ParsedStatement,
) -> KnownSplit:
    """New lines (reference-less ones carry their final key) and the lines already in the ledger."""
    refs = [ln.external_ref for ln in lines if ln.external_ref is not None]
    known_refs = await _known_refs(db, account, source, refs) if refs else set()

    keyless = [ln for ln in lines if ln.external_ref is None]
    days = {ln.booking_date or ln.date for ln in keyless}
    known_keys = await _known_keys(db, account, days)
    prior = await prior_batch_ids(db, account, statement) if keyless else set()
    bases: dict[_Identity, int] = {}

    new: list[NormalizedLine] = []
    duplicates: list[NormalizedLine] = []
    for line in lines:
        if line.external_ref is not None:
            (duplicates if line.external_ref in known_refs else new).append(line)
            continue
        identity = line.identity_tuple()
        if identity not in bases:
            bases[identity] = _handoff_base(str(account.id), line, known_keys, prior) if prior else 0
        occurrence = bases[identity] + line.occurrence
        key = _key(str(account.id), line, occurrence)
        keyed = replace(line, occurrence=occurrence, dedup_key=key)
        (duplicates if key in known_keys else new).append(keyed)
    return KnownSplit(new=tuple(new), duplicates=tuple(duplicates))
