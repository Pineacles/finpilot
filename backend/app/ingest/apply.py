"""Write the lines of one statement: merge into pending rows or insert booked rows (plan B.3.5, B.3.6).

Merging upgrades the pending row IN PLACE: same id, so everything that points at it (notes,
links, notifications) stays. The statement is the authority for the booking facts (dates, amount,
description, counterparty, source, reference); the user's own data is not touched: `id`, `date`,
`notes`, and the category when a user or an agent set it. Nothing is deleted.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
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
    inserted_by_index: dict[int, Transaction] = field(default_factory=dict)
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


def line_facts(line: NormalizedLine) -> dict[str, Any]:
    """The booking facts a statement line gives a row (JSON-safe, so they can be logged and re-applied)."""
    return {
        "booking_date": (line.booking_date or line.date).isoformat(),
        "value_date": line.value_date.isoformat() if line.value_date else None,
        "amount": str(line.amount),
        "description": line.description,
        "merchant_raw": line.merchant_raw,
        "counterparty_name": line.counterparty_name,
        "counterparty_iban": line.counterparty_iban,
        "card_last4": line.card_last4,
        "original_amount": str(line.original_amount) if line.original_amount is not None else None,
        "original_currency": line.original_currency,
        "external_ref": line.external_ref,
        "dedup_key": line.dedup_key,
        "kind": line.hint_kind,
    }


_ROW_FACT_FIELDS = (
    "booking_date",
    "value_date",
    "amount",
    "description",
    "merchant_raw",
    "counterparty_name",
    "counterparty_iban",
    "card_last4",
    "original_amount",
    "original_currency",
    "external_ref",
    "dedup_key",
)


def row_facts(row: Transaction) -> dict[str, Any]:
    """The same fields as `line_facts`, read from a row (used to remember what a merge replaced)."""
    out: dict[str, Any] = {}
    for name in _ROW_FACT_FIELDS:
        value = getattr(row, name)
        out[name] = (
            value.isoformat()
            if isinstance(value, dt.date)
            else str(value)
            if isinstance(value, Decimal)
            else value
        )
    return out


def _set_facts(row: Transaction, facts: dict[str, Any]) -> None:
    for name in _ROW_FACT_FIELDS:
        value = facts.get(name)
        if name in ("booking_date", "value_date"):
            value = dt.date.fromisoformat(value) if value else None
        elif name in ("amount", "original_amount"):
            value = Decimal(value) if value is not None else None
        setattr(row, name, value)


def apply_facts(row: Transaction, facts: dict[str, Any]) -> None:
    """Give `row` the booking facts of a statement line. Never touches id, date, notes or category.
    Empty text fields keep what the row had (a pending row knows its merchant, a statement may not)."""
    keep = {
        name: getattr(row, name)
        for name in ("description", "merchant_raw", "counterparty_name", "counterparty_iban", "card_last4")
        if not facts.get(name)
    }
    original = (row.original_amount, row.original_currency)
    _set_facts(row, facts)
    for name, value in keep.items():
        setattr(row, name, value)
    if facts.get("original_amount") is None:
        row.original_amount, row.original_currency = original
    if facts.get("kind") and row.kind == TransactionKind.REGULAR.value:
        row.kind = facts["kind"]
    row.status = "booked"


def _snapshot(row: Transaction) -> dict[str, Any]:
    """Everything a merge changes on a pending row, so it can be restored."""
    return {
        **row_facts(row),
        "status": row.status,
        "kind": row.kind,
        "source": row.source,
        "import_batch_id": row.import_batch_id,
        "match_confidence": str(row.match_confidence) if row.match_confidence is not None else None,
        "pending_expires_at": row.pending_expires_at.isoformat() if row.pending_expires_at else None,
        "void_reason": row.void_reason,
    }


def restore_snapshot(row: Transaction, snap: dict[str, Any]) -> None:
    """Put a row back to what `_snapshot` recorded (the pending state before a merge)."""
    _set_facts(row, snap)
    row.status = snap["status"]
    row.kind = snap["kind"]
    row.source = snap["source"]
    row.import_batch_id = snap["import_batch_id"]
    row.match_confidence = Decimal(snap["match_confidence"]) if snap["match_confidence"] is not None else None
    row.pending_expires_at = (
        dt.datetime.fromisoformat(snap["pending_expires_at"]) if snap["pending_expires_at"] else None
    )
    row.void_reason = snap["void_reason"]
    row.needs_review = False
    row.review_reason = None


def _merge_into(row: Transaction, line: NormalizedLine, match: Match, *, source: str, batch_id: str) -> None:
    """Upgrade a pending (or revived expired) row with the booked facts of `line`, and log it."""
    entry: dict[str, Any] = {
        "at": clock.utcnow().isoformat(),
        "batch_id": batch_id,
        "previous": _snapshot(row),
        "applied": line_facts(line),
        "match": {
            "score": str(match.score),
            "reasons": list(match.reasons),
            "review_reason": match.review_reason,
            "line_index": match.line_index,
            "competitors": [
                {"pending_id": str(c.pending_id), "line_index": c.line_index, "score": str(c.score)}
                for c in match.competitors
            ],
        },
    }
    apply_facts(row, entry["applied"])
    row.source = source
    row.import_batch_id = batch_id
    row.pending_expires_at = None
    row.void_reason = None
    row.match_confidence = match.score.quantize(_CONF_Q)
    if match.review_reason:
        row.needs_review = True
        row.review_reason = match.review_reason
    row.merge_log = [*row.merge_log, entry]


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
        new_row = _new_row(
            user_id=user_id, account_id=account_id, source=source, batch_id=batch_id, line=line
        )
        result.inserted.append(new_row)
        result.inserted_by_index[line.index] = new_row
    db.add_all(result.inserted)
    await db.flush()
    await _mark_notifications_matched(db, user_id, [r.id for r in result.merged])
    return result
