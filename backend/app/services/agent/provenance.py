"""Where a transaction came from (for `GET /api/agent/transactions/{id}`) and the bulk lookup.

Provenance lists the source and the other sources' references, the statement file it was imported
from (name sanitized), the notifications linked to it (never their text), what each statement
upgrade replaced and why (from `merge_log`), who set the category and notes, and the links to a
card bill and the other side of a transfer.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ledger import ImportBatch, Notification, Transaction
from app.schemas.agent import (
    AgentTransactionDetail,
    BankText,
    DashboardTransactionDetail,
    LookupResult,
    MergeEvent,
    Provenance,
    ProvenanceBatch,
    ProvenanceNotification,
)
from app.services import transaction_service, transaction_splits
from app.services.ownership import get_owned

MAX_NOTIFICATIONS = 20
MAX_MERGE_EVENTS = 50
_FILE_NAME_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")
# merge_log `previous` and `applied` hold the booking facts under the same names
_COMPARED = (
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
)


def safe_file_name(name: str) -> str:
    """A file name an assistant can show: no path, no spaces or control characters, at most 100 characters."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    return _FILE_NAME_UNSAFE.sub("_", base)[:100] or "file"


def _at(raw: object) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(raw))
    except ValueError:
        return None


def merge_event(entry: Mapping[str, Any]) -> MergeEvent:
    """One `merge_log` entry as what was replaced, when and why."""
    previous: Mapping[str, Any] = entry.get("previous") or {}
    applied: Mapping[str, Any] = entry.get("applied") or {}
    replaced = {
        name: {"was": previous.get(name), "now": applied.get(name)}
        for name in _COMPARED
        if name in previous and name in applied and previous.get(name) != applied.get(name)
    }
    for name in ("status", "kind"):
        if name in previous:
            replaced.setdefault(name, {"was": previous[name], "now": "booked" if name == "status" else None})
    match: Mapping[str, Any] = entry.get("match") or {}
    why = {
        key: match[key] for key in ("score", "reasons", "review_reason") if match.get(key) not in (None, [])
    }
    if entry.get("reason"):
        why["reason"] = entry["reason"]
    return MergeEvent(
        at=_at(entry.get("at")),
        event=str(entry.get("action") or "merged"),
        batch_id=entry.get("batch_id"),
        replaced=replaced,
        why=why,
        estimate_replaced=entry.get("estimate_replaced"),
    )


async def _batch(db: AsyncSession, row: Transaction) -> ProvenanceBatch | None:
    if row.import_batch_id is None:
        return None
    batch = (
        await db.execute(
            select(ImportBatch).where(
                ImportBatch.id == row.import_batch_id, ImportBatch.user_id == row.user_id
            )
        )
    ).scalar_one_or_none()
    if batch is None:
        return None
    return ProvenanceBatch(
        id=batch.id,
        file_name=safe_file_name(batch.filename),
        connector=batch.connector,
        period_start=batch.period_start,
        period_end=batch.period_end,
        reconciliation=batch.reconciliation,
    )


async def _notifications(db: AsyncSession, row: Transaction) -> list[ProvenanceNotification]:
    found = (
        (
            await db.execute(
                select(Notification)
                .where(Notification.user_id == row.user_id, Notification.transaction_id == row.id)
                .order_by(Notification.received_at, Notification.id)
                .limit(MAX_NOTIFICATIONS)
            )
        )
        .scalars()
        .all()
    )
    return [
        ProvenanceNotification(id=n.id, source=n.source, received_at=n.received_at, status=n.status)
        for n in found
    ]


async def provenance_of(db: AsyncSession, row: Transaction) -> Provenance:
    return Provenance(
        source=row.source,
        source_refs=dict(row.source_refs or {}),
        external_ref=row.external_ref,
        category_source=row.category_source,
        notes_source=row.notes_source,
        amount_estimated=row.amount_estimated,
        original_amount=row.original_amount,
        original_currency=row.original_currency,
        fx_rate=row.fx_rate,
        import_batch=await _batch(db, row),
        notifications=await _notifications(db, row),
        merge_history=[merge_event(e) for e in (row.merge_log or [])[-MAX_MERGE_EVENTS:]],
        card_statement_id=row.card_statement_id,
        transfer_peer_id=row.transfer_peer_id,
        review_reason=row.review_reason,
    )


async def _bank_text(db: AsyncSession, row: Transaction) -> BankText:
    imported_at = None
    if row.import_batch_id is not None:
        imported_at = (
            await db.execute(
                select(ImportBatch.created_at).where(
                    ImportBatch.id == row.import_batch_id, ImportBatch.user_id == row.user_id
                )
            )
        ).scalar_one_or_none()
    return BankText(
        description=row.description,
        merchant_raw=row.merchant_raw,
        counterparty_name=row.counterparty_name,
        counterparty_iban=row.counterparty_iban,
        booking_date=row.booking_date,
        value_date=row.value_date,
        imported_at=imported_at,
    )


async def get_detail(db: AsyncSession, user_id: str, transaction_id: str) -> AgentTransactionDetail:
    """The transaction as the lists show it plus its provenance; 404 for an unknown or foreign id."""
    base = await transaction_service.get_transaction(db, user_id, transaction_id)
    row = await get_owned(db, Transaction, user_id, transaction_id)
    return AgentTransactionDetail(
        **base.model_dump(),
        provenance=await provenance_of(db, row),
        splits=await transaction_splits.list_splits(db, user_id, transaction_id),
    )


async def get_dashboard_detail(
    db: AsyncSession, user_id: str, transaction_id: str
) -> DashboardTransactionDetail:
    """`get_detail` plus the bank's own text, for the owner's detail sheet only."""
    detail = await get_detail(db, user_id, transaction_id)
    row = await get_owned(db, Transaction, user_id, transaction_id)
    return DashboardTransactionDetail(**detail.model_dump(), bank=await _bank_text(db, row))


async def lookup(db: AsyncSession, user_id: str, ids: Sequence[str]) -> LookupResult:
    """The rows for up to 100 ids in the order asked (deleted ones included). Unknown and foreign ids
    are listed in `missing` without telling them apart."""
    wanted = list(dict.fromkeys(ids))
    found = await transaction_service.get_transactions(db, user_id, wanted)
    by_id = {t.id: t for t in found}
    return LookupResult(
        items=[by_id[i] for i in wanted if i in by_id], missing=[i for i in wanted if i not in by_id]
    )
