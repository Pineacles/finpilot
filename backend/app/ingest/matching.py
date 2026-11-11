"""Pure matching core (plan B.3 and B.4): score a statement line against a pending row,
then assign lines to pending rows one-to-one.

No database, no I/O, no clock: dates and times are parameters, money is `Decimal`, inputs and
outputs are frozen dataclasses. Everything is deterministic and independent of input order:
ties are broken by data (score, day distance, `created_at`, ids, line `index`), never by
the position in a list.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date as Day
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from thefuzz import fuzz

from app.connectors.base import MatchPolicy
from app.core import clock
from app.ingest.normalize import normalize_merchant
from app.models.ledger import Transaction

# --------------------------------------------------------------------------- constants

W_AMOUNT = Decimal("0.5")
W_DATE = Decimal("0.3")
W_MERCHANT = Decimal("0.2")
NEUTRAL_MERCHANT = Decimal("0.5")
AMBIGUITY_BAND = Decimal("0.05")
SECOND_CHANNEL_WINDOW = timedelta(minutes=30)
SECOND_CHANNEL_MERCHANT_PERCENT = 80
_SCORE_Q = Decimal("0.000001")
_ONE = Decimal(1)
_ZERO = Decimal(0)
USER_CATEGORY_SOURCES = frozenset({"user", "agent"})


# --------------------------------------------------------------------------- policy

# Subtracted from the score of a `void` (expired) candidate that a late statement revives (B.5).
REVIVED_PENALTY = Decimal("0.1")
_HUNDRED = Decimal(100)


def tolerance_for(policy: MatchPolicy, a: Decimal, b: Decimal) -> Decimal:
    """Allowed amount difference: `max(abs tolerance, pct tolerance of the larger amount)`."""
    return max(policy.amount_tolerance_abs, policy.amount_tolerance_pct / _HUNDRED * max(abs(a), abs(b)))


def merchant_threshold(policy: MatchPolicy) -> Decimal:
    """`merchant_min_similarity` as a fraction (80 becomes 0.80)."""
    return Decimal(policy.merchant_min_similarity) / _HUNDRED


# --------------------------------------------------------------------------- views


@dataclass(frozen=True, slots=True)
class PendingView:
    """The part of a ledger row the matcher needs. Also used for booked rows (B.4 step 3)
    and `void`/`expired` rows being revived (B.5, `status = "void"`)."""

    id: UUID
    created_at: datetime
    date: Day
    amount: Decimal
    currency: str
    original_amount: Decimal | None = None
    original_currency: str | None = None
    merchant_raw: str | None = None
    card_last4: str | None = None
    source: str = ""
    category_source: str | None = None
    notes: str | None = None
    notes_source: str | None = None  # who wrote `notes`; only user or agent notes are an edit
    status: str = "pending"
    amount_estimated: bool = False

    @property
    def has_user_edits(self) -> bool:
        """Edited by a person: decided by provenance, not by notes being present (a notification
        source writes notes too)."""
        return self.category_source in USER_CATEGORY_SOURCES or self.notes_source in USER_CATEGORY_SOURCES


class LineView(Protocol):
    """What the matcher reads from a statement line (`NormalizedLine` satisfies it).
    `index` must be unique among the lines of one `assign` call and stable across re-runs."""

    @property
    def index(self) -> int: ...
    @property
    def date(self) -> Day: ...
    @property
    def booking_date(self) -> Day | None: ...
    @property
    def value_date(self) -> Day | None: ...
    @property
    def amount(self) -> Decimal: ...
    @property
    def currency(self) -> str: ...
    @property
    def original_amount(self) -> Decimal | None: ...
    @property
    def original_currency(self) -> str | None: ...
    @property
    def description(self) -> str: ...
    @property
    def merchant_raw(self) -> str | None: ...
    @property
    def card_last4(self) -> str | None: ...


@dataclass(frozen=True, slots=True)
class EventSubject:
    """A live event shaped as a line, so B.4 step 3 reuses `score()` / `assign()` unchanged.
    `date` is the event's local date; the caller computes it (no clock or timezone here)."""

    date: Day
    amount: Decimal
    currency: str
    index: int = 0
    original_amount: Decimal | None = None
    original_currency: str | None = None
    merchant_raw: str | None = None
    card_last4: str | None = None
    booking_date: Day | None = None
    value_date: Day | None = None
    description: str = ""
    amount_estimated: bool = False  # `amount` is converted from the original with a stored rate


# --------------------------------------------------------------------------- results


class Rejection(StrEnum):
    """Why a (pending, line) pair is incompatible."""

    CURRENCY_MISMATCH = "currency_mismatch"
    SIGN_MISMATCH = "sign_mismatch"
    CARD_MISMATCH = "card_mismatch"
    OUTSIDE_WINDOW = "outside_window"
    AMOUNT_OUTSIDE_TOLERANCE = "amount_outside_tolerance"
    MERCHANT_BELOW_THRESHOLD = "merchant_below_threshold"
    ORIGINAL_CURRENCY_MISMATCH = "original_currency_mismatch"


class MatchStatus(StrEnum):
    MATCHED = "matched"
    AMBIGUOUS = "ambiguous"  # merged by the ordering, but needs_review (reason ambiguous_match)
    NO_MATCH = "no_match"


class NoMatchReason(StrEnum):
    NO_CANDIDATES = "no_candidates"
    CANDIDATES_TAKEN = "candidates_taken"  # compatible pairs existed, all pending rows went elsewhere


@dataclass(frozen=True, slots=True)
class PairScore:
    """A compatible pair. `value` is in [0, 1] with 6 decimals; the parts explain it."""

    value: Decimal
    day_delta: int  # line.date - pending.date
    amount_exact: bool
    amount_difference: Decimal  # line.amount - pending.amount (account currency)
    amount_basis: str  # "account" or "original"
    amount_score: Decimal
    date_score: Decimal
    merchant_score: Decimal
    revived: bool


@dataclass(frozen=True, slots=True)
class Competitor:
    pending_id: UUID
    line_index: int
    score: Decimal


@dataclass(frozen=True, slots=True)
class Match:
    pending_id: UUID
    line_index: int
    line_amount: Decimal
    score: Decimal  # becomes match_confidence
    status: MatchStatus  # MATCHED or AMBIGUOUS
    review_reason: str | None  # "ambiguous_match", "amount_changed" or None
    reasons: tuple[str, ...]  # human-explainable codes for the review screen
    competitors: tuple[Competitor, ...]
    day_delta: int
    amount_difference: Decimal
    amount_exact: bool

    @property
    def needs_review(self) -> bool:
        return self.review_reason is not None


@dataclass(frozen=True, slots=True)
class UnmatchedLine:
    line_index: int
    status: MatchStatus = MatchStatus.NO_MATCH
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Assignment:
    """Result of `assign`. Matches are ordered by line index, unmatched pending ids by id."""

    matches: tuple[Match, ...]
    unmatched_lines: tuple[UnmatchedLine, ...]
    unmatched_pending: tuple[UUID, ...]
    matched_total: Decimal = field(default=_ZERO)


# --------------------------------------------------------------------------- similarity


def similarity_percent(a: str, b: str) -> int:
    """Similarity of two already normalised strings, 0..100. The single place that touches
    thefuzz (`token_set_ratio`); swap the body to change the algorithm."""
    if not a or not b:
        return 0
    return int(fuzz.token_set_ratio(a, b))


def strict_similarity_percent(a: str, b: str) -> int:
    """The lower of the token-set and the token-sort similarity: the first alone calls "coop pronto
    zurich" and "coop city zurich" 81 % alike (the shared words win), the second sees the different
    shop. For decisions that DROP a line as a repeat; scoring pending rows keeps `similarity_percent`."""
    if not a or not b:
        return 0
    return int(min(fuzz.token_set_ratio(a, b), fuzz.token_sort_ratio(a, b)))


def merchant_score(pending_merchant: str | None, line_merchant: str | None) -> Decimal:
    """0..1 merchant similarity of two raw strings; 0.5 (neutral) when either side has none."""
    a = normalize_merchant(pending_merchant)
    b = normalize_merchant(line_merchant)
    if not a or not b:
        return NEUTRAL_MERCHANT
    return Decimal(similarity_percent(a, b)) / 100


# --------------------------------------------------------------------------- scoring


def _q(value: Decimal) -> Decimal:
    return value.quantize(_SCORE_Q, rounding=ROUND_HALF_UP)


def _sign(value: Decimal) -> int:
    return (value > 0) - (value < 0)


def _day_part(day_delta: int, policy: MatchPolicy) -> tuple[bool, Decimal]:
    """(inside the window, date_score). `1 - |d| / (window + 1)` using the window of that side."""
    window = policy.window_before_days if day_delta >= 0 else policy.window_after_days
    if abs(day_delta) > window:
        return False, _ZERO
    return True, _q(_ONE - Decimal(abs(day_delta)) / Decimal(window + 1))


def _original_pair(pending: PendingView, line: LineView, policy: MatchPolicy) -> bool:
    """Both sides carry the same foreign currency and amount, and the policy allows it."""
    if not policy.match_on_original_amount:
        return False
    if pending.original_amount is None or line.original_amount is None:
        return False
    p_cur = (pending.original_currency or "").upper()
    l_cur = (line.original_currency or "").upper()
    return bool(p_cur) and p_cur == l_cur and pending.original_amount == line.original_amount


def _is_estimated(pending: PendingView, line: LineView) -> bool:
    return pending.amount_estimated or bool(getattr(line, "amount_estimated", False))


def _original_facts(pending: PendingView, line: LineView) -> str:
    """How the foreign-currency facts of an estimated pair compare: "currency" (both carry an
    original currency and they differ), "equal" or "different" (same currency: the original amounts),
    or "unknown" (a side has no original, so only the account-currency amount can be compared)."""
    p_cur = (pending.original_currency or "").upper()
    l_cur = (line.original_currency or "").upper()
    if p_cur and l_cur and p_cur != l_cur:
        return "currency"
    if p_cur and p_cur == l_cur and pending.original_amount is not None and line.original_amount is not None:
        return "equal" if pending.original_amount == line.original_amount else "different"
    return "unknown"


def estimated_tolerance(policy: MatchPolicy, a: Decimal, b: Decimal) -> Decimal:
    """Allowed difference for an estimated amount: the wider `estimated_amount_tolerance_pct`."""
    return max(
        policy.amount_tolerance_abs, policy.estimated_amount_tolerance_pct / _HUNDRED * max(abs(a), abs(b))
    )


def _amount_part(
    pending: PendingView, line: LineView, policy: MatchPolicy, estimated: bool
) -> tuple[str, bool, Decimal] | Rejection:
    """(basis, exact, amount_score) of a pair, or the rejection."""
    if estimated:
        facts = _original_facts(pending, line)
        if facts == "currency":
            return Rejection.ORIGINAL_CURRENCY_MISMATCH
        if facts == "different":
            return Rejection.AMOUNT_OUTSIDE_TOLERANCE
        if facts == "equal":
            return "original", True, _ONE
    elif _original_pair(pending, line, policy):
        return "original", True, _ONE
    gap = abs(line.amount - pending.amount)
    if gap == 0:
        return "account", True, _ONE
    allowed = (
        estimated_tolerance(policy, pending.amount, line.amount)
        if estimated
        else tolerance_for(policy, pending.amount, line.amount)
    )
    if gap > allowed:
        return Rejection.AMOUNT_OUTSIDE_TOLERANCE
    return "account", False, _q(_ONE - gap / allowed)


def evaluate(pending: PendingView, line: LineView, policy: MatchPolicy) -> PairScore | Rejection:
    """Full decision for one pair: a `PairScore` when compatible, else the first `Rejection`.

    Check order (fixed, so the reported reason is deterministic): currency, sign, card, date,
    amount, merchant.
    """
    if pending.currency.upper() != line.currency.upper():
        return Rejection.CURRENCY_MISMATCH
    if _sign(pending.amount) != _sign(line.amount):
        return Rejection.SIGN_MISMATCH
    if pending.card_last4 and line.card_last4 and pending.card_last4 != line.card_last4:
        return Rejection.CARD_MISMATCH

    day_delta = (line.date - pending.date).days
    in_window, date_score = _day_part(day_delta, policy)
    if not in_window:
        return Rejection.OUTSIDE_WINDOW

    difference = line.amount - pending.amount
    estimated = _is_estimated(pending, line)
    part = _amount_part(pending, line, policy, estimated)
    if isinstance(part, Rejection):
        return part
    basis, exact, amount_score = part

    m_score = merchant_score(pending.merchant_raw, line.merchant_raw)
    needs_merchant = policy.merchant_required_for_tolerance or estimated
    if not exact and needs_merchant and m_score < merchant_threshold(policy):
        return Rejection.MERCHANT_BELOW_THRESHOLD

    value = W_AMOUNT * amount_score + W_DATE * date_score + W_MERCHANT * m_score
    revived = pending.status == "void"
    if revived:
        value = max(_ZERO, value - REVIVED_PENALTY)
    return PairScore(
        value=_q(value),
        day_delta=day_delta,
        amount_exact=exact,
        amount_difference=difference,
        amount_basis=basis,
        amount_score=amount_score,
        date_score=date_score,
        merchant_score=m_score,
        revived=revived,
    )


def score(pending: PendingView, line: LineView, policy: MatchPolicy) -> PairScore | None:
    """Plan B.3.2: the pair's score, or `None` when incompatible. Use `evaluate` for the reason."""
    result = evaluate(pending, line, policy)
    return result if isinstance(result, PairScore) else None


def candidate_date_range(lines: Sequence[LineView], policy: MatchPolicy) -> tuple[Day, Day] | None:
    """Plan B.3.1: the `date` range of pending rows worth loading for these lines."""
    if not lines:
        return None
    earliest = min(line.date for line in lines)
    latest = max(line.date for line in lines)
    return earliest - timedelta(days=policy.window_before_days), latest + timedelta(
        days=policy.window_after_days
    )


# --------------------------------------------------------------------------- assignment


@dataclass(frozen=True, slots=True)
class _Pair:
    pending: PendingView
    line: LineView
    pair_score: PairScore

    @property
    def sort_key(self) -> tuple[Decimal, int, datetime, UUID, int]:
        return (
            -self.pair_score.value,
            abs(self.pair_score.day_delta),
            self.pending.created_at,
            self.pending.id,
            self.line.index,
        )


def _interchangeable_pending(a: PendingView, b: PendingView) -> bool:
    """B.3.4: same amount, same date, no merchant on either, no user or agent edits."""
    return (
        a.amount == b.amount
        and a.currency.upper() == b.currency.upper()
        and a.date == b.date
        and not normalize_merchant(a.merchant_raw)
        and not normalize_merchant(b.merchant_raw)
        and not a.has_user_edits
        and not b.has_user_edits
    )


def _line_signature(line: LineView) -> tuple[object, ...]:
    return (
        line.date,
        line.booking_date,
        line.value_date,
        line.amount,
        line.currency.upper(),
        line.original_amount,
        (line.original_currency or "").upper(),
        line.card_last4,
        normalize_merchant(line.merchant_raw),
        " ".join(line.description.split()).casefold(),
    )


def _interchangeable_lines(a: LineView, b: LineView) -> bool:
    """Two lines that differ only by position: merging either into a pending row is invisible."""
    return _line_signature(a) == _line_signature(b)


def _check_unique(pendings: Sequence[PendingView], lines: Sequence[LineView]) -> None:
    if len({p.id for p in pendings}) != len(pendings):
        raise ValueError("duplicate pending id")
    if len({line.index for line in lines}) != len(lines):
        raise ValueError("duplicate line index")


def _competitors(
    chosen: _Pair, by_line: dict[int, list[_Pair]], by_pending: dict[UUID, list[_Pair]]
) -> list[_Pair]:
    """Compatible other pairs for the same line or pending within the ambiguity band whose
    swap would be visible (B.3.4)."""
    found: list[_Pair] = []
    for other in by_line[chosen.line.index]:
        if (
            other.pending.id != chosen.pending.id
            and abs(other.pair_score.value - chosen.pair_score.value) <= AMBIGUITY_BAND
            and not _interchangeable_pending(chosen.pending, other.pending)
        ):
            found.append(other)
    for other in by_pending[chosen.pending.id]:
        if (
            other.line.index != chosen.line.index
            and abs(other.pair_score.value - chosen.pair_score.value) <= AMBIGUITY_BAND
            and not _interchangeable_lines(chosen.line, other.line)
        ):
            found.append(other)
    return found


def _tolerance_exceeded(pair: PairScore, pending: PendingView, line: LineView, policy: MatchPolicy) -> bool:
    """B.3.5 `amount_changed`: the statement amount differs by more than the policy tolerance.
    Original-amount matches are never flagged: the booked amount legitimately differs there."""
    if pair.amount_basis == "original" or _is_estimated(pending, line):
        return False  # an estimate changing to the booked amount is expected, not a finding
    return abs(pair.amount_difference) > tolerance_for(policy, pending.amount, line.amount)


def _build_match(chosen: _Pair, competitors: list[_Pair], policy: MatchPolicy) -> Match:
    ps = chosen.pair_score
    reasons: list[str] = ["exact_amount" if ps.amount_exact else "amount_within_tolerance"]
    if ps.amount_basis == "original":
        reasons.append("original_amount_equal")
    if ps.revived:
        reasons.append("revived_expired_pending")
    if chosen.pending.amount_estimated:
        reasons.append("estimate_replaced")
    review_reason: str | None = None
    status = MatchStatus.MATCHED
    if competitors:
        status = MatchStatus.AMBIGUOUS
        review_reason = "ambiguous_match"
        reasons.append("competing_pair_within_band")
    if _tolerance_exceeded(ps, chosen.pending, chosen.line, policy):
        reasons.append("amount_changed")
        if review_reason is None:
            review_reason = "amount_changed"
    comp = tuple(
        sorted(
            (Competitor(c.pending.id, c.line.index, c.pair_score.value) for c in competitors),
            key=lambda c: (-c.score, c.line_index, c.pending_id),
        )
    )
    return Match(
        pending_id=chosen.pending.id,
        line_index=chosen.line.index,
        line_amount=chosen.line.amount,
        score=ps.value,
        status=status,
        review_reason=review_reason,
        reasons=tuple(reasons),
        competitors=comp,
        day_delta=ps.day_delta,
        amount_difference=ps.amount_difference,
        amount_exact=ps.amount_exact,
    )


def assign(pendings: Sequence[PendingView], lines: Sequence[LineView], policy: MatchPolicy) -> Assignment:
    """Plan B.3.3 and B.3.4: one-to-one, deterministic assignment.

    Sorts all compatible pairs by (score desc, |day delta| asc, pending.created_at asc,
    pending.id asc, line.index asc) and takes them greedily, skipping used rows and lines.
    The result does not depend on the order of `pendings` or `lines`. A chosen pair whose
    swap partner scored within 0.05 and would be visible gets status AMBIGUOUS.
    Raises ValueError on duplicate pending ids or duplicate line indexes.
    """
    _check_unique(pendings, lines)
    pairs: list[_Pair] = []
    rejections: dict[int, set[Rejection]] = {line.index: set() for line in lines}
    for line in lines:
        for pending in pendings:
            result = evaluate(pending, line, policy)
            if isinstance(result, PairScore):
                pairs.append(_Pair(pending, line, result))
            else:
                rejections[line.index].add(result)
    by_line: dict[int, list[_Pair]] = {}
    by_pending: dict[UUID, list[_Pair]] = {}
    for pair in pairs:
        by_line.setdefault(pair.line.index, []).append(pair)
        by_pending.setdefault(pair.pending.id, []).append(pair)

    used_pending: set[UUID] = set()
    used_lines: set[int] = set()
    matches: list[Match] = []
    for pair in sorted(pairs, key=lambda p: p.sort_key):
        if pair.pending.id in used_pending or pair.line.index in used_lines:
            continue
        used_pending.add(pair.pending.id)
        used_lines.add(pair.line.index)
        matches.append(_build_match(pair, _competitors(pair, by_line, by_pending), policy))
    matches.sort(key=lambda m: m.line_index)

    unmatched: list[UnmatchedLine] = []
    for line in sorted(lines, key=lambda x: x.index):
        if line.index in used_lines:
            continue
        reasons: list[str] = []
        if not pendings:
            reasons.append(NoMatchReason.NO_CANDIDATES.value)
        else:
            reasons.extend(sorted(r.value for r in rejections[line.index]))
            if line.index in by_line:
                reasons.append(NoMatchReason.CANDIDATES_TAKEN.value)
        unmatched.append(UnmatchedLine(line_index=line.index, reasons=tuple(reasons)))

    total = _ZERO
    for m in matches:
        total += m.line_amount
    return Assignment(
        matches=tuple(matches),
        unmatched_lines=tuple(unmatched),
        unmatched_pending=tuple(sorted(p.id for p in pendings if p.id not in used_pending)),
        matched_total=total,
    )


# --------------------------------------------------------------------------- B.4 helpers


@dataclass(frozen=True, slots=True)
class EventView:
    """A live event as step B.4.4 needs it."""

    source: str
    event_at: datetime  # aware
    amount: Decimal
    currency: str
    merchant_raw: str | None = None


def is_second_channel(existing: PendingView, event: EventView) -> bool:
    """B.4.4: `existing` (a pending row) is the same purchase seen through another channel:
    different source, created within 30 minutes of the event, same amount and currency, and
    merchant similarity >= 80 when both sides have a merchant."""
    if existing.source == event.source:
        return False
    if abs(existing.created_at - event.event_at) > SECOND_CHANNEL_WINDOW:
        return False
    if existing.amount != event.amount or existing.currency.upper() != event.currency.upper():
        return False
    a = normalize_merchant(existing.merchant_raw)
    b = normalize_merchant(event.merchant_raw)
    if a and b and similarity_percent(a, b) < SECOND_CHANNEL_MERCHANT_PERCENT:
        return False
    return True


def pick_second_channel(candidates: Sequence[PendingView], event: EventView) -> PendingView | None:
    """Closest in time wins; ties by `created_at`, then id. Independent of input order."""
    fits = [c for c in candidates if is_second_channel(c, event)]
    if not fits:
        return None
    return min(fits, key=lambda c: (abs(c.created_at - event.event_at), c.created_at, c.id))


# --------------------------------------------------------------------------- database wrapper

REVIVE_EXPIRED_DAYS = 30


@dataclass(frozen=True, slots=True)
class PendingMatches:
    """`assign` result plus the ledger rows it refers to (by id string)."""

    assignment: Assignment
    rows: dict[str, Transaction]


def _view(row: Transaction) -> PendingView:
    return PendingView(
        id=UUID(row.id),
        created_at=row.created_at,
        date=row.date,
        amount=row.amount,
        currency=row.currency,
        original_amount=row.original_amount,
        original_currency=row.original_currency,
        merchant_raw=row.merchant_raw,
        card_last4=row.card_last4,
        source=row.source,
        category_source=row.category_source,
        notes=row.notes,
        notes_source=row.notes_source,
        status=row.status,
        amount_estimated=row.amount_estimated,
    )


async def load_candidates(
    db: AsyncSession, user_id: str, account_id: str, lines: Sequence[LineView], policy: MatchPolicy
) -> list[Transaction]:
    """Plan B.3.1: pending rows in the date window, plus `void/expired` rows younger than 30 days
    (B.5), which a very late statement may still revive."""
    window = candidate_date_range(lines, policy)
    if window is None:
        return []
    first, last = window
    revive_after = clock.utcnow() - timedelta(days=REVIVE_EXPIRED_DAYS)
    result = await db.execute(
        select(Transaction).where(
            Transaction.user_id == user_id,
            Transaction.account_id == account_id,
            Transaction.date >= first,
            Transaction.date <= last,
            or_(
                Transaction.status == "pending",
                and_(
                    Transaction.status == "void",
                    Transaction.void_reason == "expired",
                    Transaction.updated_at >= revive_after,
                ),
            ),
        )
    )
    return list(result.scalars().all())


async def match_against_pending(
    db: AsyncSession, user_id: str, account_id: str, lines: Sequence[LineView], policy: MatchPolicy
) -> PendingMatches:
    """Plan B.3.1 to B.3.4 for one account: load the candidates and assign lines to them."""
    rows = await load_candidates(db, user_id, account_id, lines, policy)
    assignment = assign([_view(r) for r in rows], lines, policy)
    return PendingMatches(assignment=assignment, rows={r.id: r for r in rows})
