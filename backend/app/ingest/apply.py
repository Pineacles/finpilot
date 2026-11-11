"""Write the lines of one statement: merge into pending rows or insert booked rows (plan B.3.5, B.3.6).

Merging upgrades the pending row IN PLACE: same id, so everything that points at it (notes,
links, notifications) stays. The statement is the authority for the booking facts (dates, amount,
description, counterparty, source, reference); the user's own data is not touched: `id`, `date`,
`notes`, and the category when a user or an agent set it. Nothing is deleted.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingest.matching import Match, PendingMatches
from app.ingest.normalize import NormalizedLine
from app.ingest.report import MergeNote
from app.models.enums import NotificationStatus, TransactionKind
from app.models.ledger import Notification, Transaction

MERCHANT_MAX = 255
_CONF_Q = Decimal("0.001")
UNKNOWN_MERCHANT = "Unknown"


@dataclass(slots=True)
class ApplyResult:
    inserted: list[Transaction] = field(default_factory=list)
    merged: list[Transaction] = field(default_factory=list)
    notes: list[MergeNote] = field(default_factory=list)

    @property
    def flagged(self) -> int:
        return sum(1 for r in self.merged if r.needs_review)


def display_merchant(line: NormalizedLine) -> str:
    """The first-guess display name; the categorization step may replace it."""
    return (line.counterparty_name or line.merchant_raw or line.description or UNKNOWN_MERCHANT)[
        :MERCHANT_MAX
    ]


def _kind(line: NormalizedLine) -> str:
    return line.hint_kind or TransactionKind.REGULAR.value


def _original(line: NormalizedLine) -> tuple[Decimal | None, str | None]:
    if line.original_amount is None:
        return None, None
    return line.original_amount, line.original_currency


def _new_row(
    *, user_id: str, account_id: str, source: str, batch_id: str, line: NormalizedLine
) -> Transaction:
    original_amount, original_currency = _original(line)
    return Transaction(
        user_id=user_id,
        account_id=account_id,
        status="booked",
        kind=_kind(line),
        date=line.date,
        booking_date=line.booking_date or line.date,
        value_date=line.value_date,
        amount=line.amount,
        currency=line.currency,
        original_amount=original_amount,
        original_currency=original_currency,
        description=line.description,
        merchant_raw=line.merchant_raw,
        merchant=display_merchant(line),
        counterparty_name=line.counterparty_name,
        counterparty_iban=line.counterparty_iban,
        card_last4=line.card_last4,
        source=source,
        external_ref=line.external_ref,
        dedup_key=line.dedup_key,
        import_batch_id=batch_id,
    )


def _merge_into(row: Transaction, line: NormalizedLine, match: Match, *, source: str, batch_id: str) -> None:
    """Upgrade a pending (or revived expired) row with the booked facts of `line`."""
    row.status = "booked"
    row.booking_date = line.booking_date or line.date
    row.value_date = line.value_date
    row.amount = line.amount
    row.description = line.description or row.description
    row.merchant_raw = line.merchant_raw or row.merchant_raw
    row.counterparty_name = line.counterparty_name or row.counterparty_name
    row.counterparty_iban = line.counterparty_iban or row.counterparty_iban
    row.card_last4 = line.card_last4 or row.card_last4
    original_amount, original_currency = _original(line)
    if original_amount is not None:
        row.original_amount, row.original_currency = original_amount, original_currency
    if line.hint_kind and row.kind == TransactionKind.REGULAR.value:
        row.kind = line.hint_kind
    row.source = source
    row.external_ref = line.external_ref
    row.dedup_key = line.dedup_key
    row.import_batch_id = batch_id
    row.pending_expires_at = None
    row.void_reason = None
    row.match_confidence = match.score.quantize(_CONF_Q)
    if match.review_reason:
        row.needs_review = True
        row.review_reason = match.review_reason


async def _mark_notifications_matched(db: AsyncSession, user_id: str, transaction_ids: Sequence[str]) -> None:
    if not transaction_ids:
        return
    await db.execute(
        update(Notification)
        .where(
            Notification.user_id == user_id,
            Notification.transaction_id.in_(list(transaction_ids)),
            Notification.status == NotificationStatus.PENDING_CREATED.value,
        )
        .values(status=NotificationStatus.MATCHED.value)
    )


async def apply(
    db: AsyncSession,
    *,
    user_id: str,
    account_id: str,
    source: str,
    batch_id: str,
    lines: Sequence[NormalizedLine],
    matches: PendingMatches,
) -> ApplyResult:
    """Merge the matched lines into their pending rows and insert every other line as a booked row."""
    result = ApplyResult()
    by_index = {line.index: line for line in lines}
    merged_line_indexes: set[int] = set()
    for match in matches.assignment.matches:
        row = matches.rows[str(match.pending_id)]
        line = by_index[match.line_index]
        _merge_into(row, line, match, source=source, batch_id=batch_id)
        merged_line_indexes.add(match.line_index)
        result.merged.append(row)
        result.notes.append(
            MergeNote(
                transaction_id=row.id,
                line_index=match.line_index,
                score=match.score,
                reasons=list(match.reasons),
                review_reason=match.review_reason,
            )
        )
    for line in lines:
        if line.index in merged_line_indexes:
            continue
        result.inserted.append(
            _new_row(user_id=user_id, account_id=account_id, source=source, batch_id=batch_id, line=line)
        )
    db.add_all(result.inserted)
    await db.flush()
    await _mark_notifications_matched(db, user_id, [r.id for r in result.merged])
    return result
