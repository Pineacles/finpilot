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
from datetime import date, timedelta
from itertools import islice

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import ParsedStatement
from app.ingest import batches
from app.ingest.expire import DELETED_BY_USER
from app.ingest.matching import similarity_percent, strict_similarity_percent
from app.ingest.normalize import NormalizedLine, dedup_key, normalize_merchant
from app.models.account import Account
from app.models.ledger import Transaction

_CHUNK = 5000
_Identity = tuple[date | None, date | None, str, str]


@dataclass(frozen=True, slots=True)
class KnownSplit:
    new: tuple[NormalizedLine, ...]
    duplicates: tuple[NormalizedLine, ...]
    # Lines inserted although another source holds a row that may be the same payment: both the
    # new row (by line index) and the existing rows are flagged `possible_duplicate`.
    suspect_lines: frozenset[int] = frozenset()
    suspect_row_ids: frozenset[str] = frozenset()
    cross_source_matches: int = 0  # lines recognised as a row another source already imported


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
        # references this source gave to rows that another source imported first
        linked = await db.execute(
            select(Transaction.source_refs[source].as_string()).where(
                Transaction.user_id == account.user_id,
                Transaction.account_id == account.id,
                Transaction.source_refs[source].as_string().in_(chunk),
            )
        )
        found.update(r for r in linked.scalars() if r is not None)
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
    new, merged = await _merge_manual_transfers(db, account, source, new)
    split = await _cross_source(db, account, source, new, duplicates)
    if not merged:
        return split
    return replace(
        split,
        duplicates=(*split.duplicates, *merged),
        cross_source_matches=split.cross_source_matches + len(merged),
    )


# A manual transfer leg is dated by the person who booked it; the bank books it a few days later.
TRANSFER_DATE_TOLERANCE_DAYS = 3


async def _merge_manual_transfers(
    db: AsyncSession, account: Account, source: str, new: list[NormalizedLine]
) -> tuple[list[NormalizedLine], list[NormalizedLine]]:
    """Statement lines that are the bank's booking of a manual transfer leg of this account.

    A leg (source `manual`, kind `transfer`, booked) with the line's amount, dated within
    `TRANSFER_DATE_TOLERANCE_DAYS` of the line's booking date, is that payment: the line's booking
    facts are merged into the leg (its booking and value date, description, key) instead of
    inserting a second row, and a reference the line carries is recorded in `source_refs`. Lines pair
    with legs one to one, nearest date first. Returns (lines still new, lines merged)."""
    from app.ingest import apply  # apply imports matching; keep the import graph acyclic

    candidates = [ln for ln in new if ln.hint_kind != "settlement"]
    if not candidates:
        return new, []
    days = [ln.booking_date or ln.date for ln in candidates]
    margin = timedelta(days=TRANSFER_DATE_TOLERANCE_DAYS)
    legs = list(
        (
            await db.execute(
                select(Transaction)
                .where(
                    Transaction.user_id == account.user_id,
                    Transaction.account_id == account.id,
                    Transaction.source == "manual",
                    Transaction.kind == "transfer",
                    Transaction.status == "booked",
                    Transaction.date >= min(days) - margin,
                    Transaction.date <= max(days) + margin,
                )
                .order_by(Transaction.date, Transaction.id)
            )
        )
        .scalars()
        .all()
    )
    free = [leg for leg in legs if leg.dedup_key is None and source not in (leg.source_refs or {})]
    merged: list[NormalizedLine] = []
    for line in sorted(candidates, key=lambda ln: ln.index):
        day = line.booking_date or line.date
        near = [
            leg
            for leg in free
            if leg.amount == line.amount and abs((leg.date - day).days) <= TRANSFER_DATE_TOLERANCE_DAYS
        ]
        if not near:
            continue
        leg = min(near, key=lambda r: (abs((r.date - day).days), r.date, r.id))
        free.remove(leg)
        kept_ref = leg.external_ref  # the leg's own key (idempotency, undo), not the bank's
        apply.apply_facts(leg, apply.line_facts(line))
        leg.external_ref = kept_ref
        if line.external_ref:
            leg.source_refs = {**(leg.source_refs or {}), source: line.external_ref}
        merged.append(line)
    taken = {ln.index for ln in merged}
    return [ln for ln in new if ln.index not in taken], merged


# Similarity (percent, `strict_similarity_percent`) two texts of the same payment must reach before a
# line is dropped as a repeat. "coop pronto" and "coop city" on the same day and amount are two
# shops: they stay below the line and are flagged instead of merged.
TEXT_SIMILARITY_MIN = 75
# Looking for a twin of a row that is about to come back is deliberately more lenient (a hit only
# asks the user to confirm), and uses the plain token-set similarity.
TWIN_SIMILARITY_MIN = 80

# Words a payment type adds to the text, not the merchant: they are dropped before comparing, so
# "Kartenzahlung Coop Zuerich" and "COOP ZUERICH" read the same. Lowercase, one word each; a
# phrase is listed as its words.
GENERIC_PAYMENT_TOKENS = frozenset(
    {
        "kartenzahlung",
        "kartenkauf",
        "zahlung",
        "einkauf",
        "lastschrift",
        "gutschrift",
        "belastung",
        "debitkarte",
        "kreditkarte",
        "twint",
        "card",
        "payment",
        "purchase",
        "debit",
        "credit",
        "pos",
        "paiement",
        "achat",
        "carte",
        "pagamento",
        "acquisto",
        "carta",
    }
)


def strip_generic_tokens(text: str) -> str:
    """`text` (already normalised) without the payment-type words of `GENERIC_PAYMENT_TOKENS` and
    without repeated words (a row's description and merchant often say the same thing twice)."""
    seen: dict[str, None] = {}
    for word in text.split():
        if word not in GENERIC_PAYMENT_TOKENS:
            seen.setdefault(word)
    return " ".join(seen)


def _line_text(line: NormalizedLine) -> str:
    return strip_generic_tokens(
        normalize_merchant(
            " ".join(t for t in (line.description, line.merchant_raw, line.counterparty_name) if t)
        )
    )


def _row_text(row: Transaction) -> str:
    return strip_generic_tokens(
        normalize_merchant(" ".join(t for t in (row.description, row.merchant_raw, row.merchant) if t))
    )


def _similarity(line: NormalizedLine, row: Transaction) -> int:
    a, b = _line_text(line), _row_text(row)
    return strict_similarity_percent(a, b) if a and b else 0


PLACEHOLDER_MERCHANTS = frozenset({"", "pending", "unknown"})  # names that mean "not known yet"


def rows_alike(a: Transaction, b: Transaction) -> bool:
    """Could two ledger rows be the same payment, judged by their texts? A row with no usable text
    (a notification that only knew the amount) cannot contradict the other, so it is alike."""

    def text(row: Transaction) -> str:
        merchant = "" if (row.merchant or "").strip().lower() in PLACEHOLDER_MERCHANTS else row.merchant
        return strip_generic_tokens(
            normalize_merchant(" ".join(t for t in (row.description, row.merchant_raw, merchant) if t))
        )

    left, right = text(a), text(b)
    return not left or not right or similarity_percent(left, right) >= TWIN_SIMILARITY_MIN


def _value_dates_agree(line: NormalizedLine, row: Transaction) -> bool:
    """A missing value date matches anything (only camt.053 has one); two different ones do not."""
    return line.value_date is None or row.value_date is None or line.value_date == row.value_date


def _pair_key(booking: date | None, amount: object) -> tuple[date | None, object]:
    return (booking, amount)


async def _cross_source(
    db: AsyncSession,
    account: Account,
    source: str,
    new: list[NormalizedLine],
    duplicates: list[NormalizedLine],
) -> KnownSplit:
    """The same payment exported by two sources (camt.053 and a CSV of the same account).

    A row of ANOTHER source with the same booking date and amount (value dates only have to agree
    when both sources give one) is the same payment when the lines pair up one to one and their
    texts are similar: the line is a duplicate,
    and a reference it carries is recorded on the row (`source_refs`) so later imports from either
    source find it by reference. Anything less certain inserts the line and flags it and the
    existing rows `possible_duplicate`: never silently double counted, never silently dropped.
    """
    if not new:
        return KnownSplit(new=(), duplicates=tuple(duplicates))
    # settlement lines belong to `settle`: they are never compared with purchases
    comparable = [ln for ln in new if ln.hint_kind != "settlement"]
    days = {ln.booking_date or ln.date for ln in comparable}
    rows = (
        (
            await db.execute(
                select(Transaction)
                .where(
                    Transaction.user_id == account.user_id,
                    Transaction.account_id == account.id,
                    # a row the user deleted still counts as known: it must not come back from another source
                    or_(
                        Transaction.status == "booked",
                        and_(Transaction.status == "void", Transaction.void_reason == DELETED_BY_USER),
                    ),
                    Transaction.source != source,
                    # card settlement rows and stand-ins are bill payments, never a purchase's twin
                    Transaction.kind != "settlement",
                    Transaction.source != "derived",
                    Transaction.booking_date.in_(sorted(days)),
                )
                .order_by(Transaction.created_at, Transaction.id)
            )
        )
        .scalars()
        .all()
    )
    candidates: dict[object, list[Transaction]] = {}
    for row in rows:
        if source in (row.source_refs or {}):
            continue  # already linked to a line of this source
        candidates.setdefault(_pair_key(row.booking_date, row.amount), []).append(row)
    groups: dict[object, list[NormalizedLine]] = {}
    for line in comparable:
        groups.setdefault(_pair_key(line.booking_date or line.date, line.amount), []).append(line)

    recognised: set[int] = set()
    suspect_lines: set[int] = set()
    suspect_rows: set[str] = set()
    for key, lines in groups.items():
        cands = candidates.get(key, [])
        if not cands:
            continue
        pairing = _pair(lines, cands) if len(lines) == len(cands) else None
        if pairing is None:
            suspect_lines.update(ln.index for ln in lines)
            suspect_rows.update(r.id for r in cands)
            continue
        for line, row in pairing:
            recognised.add(line.index)
            if line.external_ref:
                row.source_refs = {**(row.source_refs or {}), source: line.external_ref}
    still_new = tuple(ln for ln in new if ln.index not in recognised)
    found = tuple(ln for ln in new if ln.index in recognised)
    return KnownSplit(
        new=still_new,
        duplicates=tuple(duplicates) + found,
        suspect_lines=frozenset(suspect_lines),
        suspect_row_ids=frozenset(suspect_rows),
        cross_source_matches=len(found),
    )


def _pair(
    lines: list[NormalizedLine], rows: list[Transaction]
) -> list[tuple[NormalizedLine, Transaction]] | None:
    """One-to-one pairing by best text similarity; None when any pair is not similar enough."""
    free = list(rows)
    pairs: list[tuple[NormalizedLine, Transaction]] = []
    for line in sorted(lines, key=lambda ln: ln.index):
        compatible = [r for r in free if _value_dates_agree(line, r)]
        if not compatible:
            return None
        best = max(compatible, key=lambda r: (_similarity(line, r), -free.index(r)))
        if _similarity(line, best) < TEXT_SIMILARITY_MIN:
            return None
        free.remove(best)
        pairs.append((line, best))
    return pairs
