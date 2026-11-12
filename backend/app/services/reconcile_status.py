"""Per-account statement check status for the accounts and cards page.

Nothing is computed here: `ingest.reconcile` already stores a status and the difference on every
imported statement (`import_batches.reconciliation`, balances in `opening_balance` and
`closing_balance`), and `ingest.settle` stores each card bill's total and difference
(`card_statements`). This module reads them together, per account, in the four words the page shows.

balanced    the statement or bill adds up (a difference the owner accepted counts as balanced)
unverified  imported, but nothing independent confirms it (no balances in the file, no bill yet)
gap         a statement before this one is missing or does not match
mismatch    the ledger does not add up to the statement or the bill
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.enums import BatchStatus, CardStatementStatus, Reconciliation
from app.models.ledger import CardStatement, ImportBatch

BALANCED = Reconciliation.BALANCED.value
UNVERIFIED = Reconciliation.UNVERIFIED.value
GAP = Reconciliation.GAP.value
MISMATCH = Reconciliation.MISMATCH.value
_SEVERITY = {BALANCED: 0, UNVERIFIED: 1, GAP: 2, MISMATCH: 3}
_BATCH_STATUS = {
    Reconciliation.BALANCED.value: BALANCED,
    Reconciliation.MISMATCH.value: MISMATCH,
    Reconciliation.GAP.value: GAP,
    Reconciliation.UNVERIFIED.value: UNVERIFIED,
    Reconciliation.NOT_APPLICABLE.value: UNVERIFIED,  # CSV and PDF carry no balances to prove anything
}
_BILL_STATUS = {
    CardStatementStatus.MATCHED.value: BALANCED,
    CardStatementStatus.MISMATCH.value: MISMATCH,
    CardStatementStatus.MANUAL.value: BALANCED,  # accepted by the owner
}


def worst(statuses: list[str]) -> str:
    return max(statuses, key=_SEVERITY.__getitem__) if statuses else UNVERIFIED


def _batch_check(batch: ImportBatch) -> dict[str, Any]:
    status = _BATCH_STATUS.get(batch.reconciliation, UNVERIFIED)
    return {
        "id": batch.id,
        "source": "statement",
        "status": status,
        "period_start": batch.period_start,
        "period_end": batch.period_end,
        "statement_total": batch.closing_balance,
        "difference": batch.reconciliation_diff if status != BALANCED else None,
        "accepted": batch.adjustment_amount is not None,
        "reason": batch.adjustment_reason,
        "label": batch.filename,
    }


def _bill_check(bill: CardStatement) -> dict[str, Any]:
    status = _BILL_STATUS.get(bill.status, UNVERIFIED)
    accepted = bill.status == CardStatementStatus.MANUAL.value
    return {
        "id": bill.id,
        "source": "card_bill",
        "status": status,
        "period_start": bill.covered_from,
        "period_end": bill.covered_to or bill.bill_date,
        "statement_total": bill.amount_due,
        "difference": bill.difference if status != BALANCED or accepted else None,
        "accepted": accepted,
        "reason": None,
        "label": None,
    }


def _sort_key(check: dict[str, Any]) -> Any:
    return (check["period_end"] is not None, check["period_end"], check["id"])


async def reconcile_status(db: AsyncSession, user_id: str, *, limit: int = 6) -> list[dict[str, Any]]:
    """Every bank and card account with the check of its statements (newest first, `limit` each)."""
    accounts = (
        (
            await db.execute(
                select(Account)
                .where(Account.user_id == user_id, Account.kind.in_(("bank", "card")))
                .order_by(Account.name, Account.id)
            )
        )
        .scalars()
        .all()
    )
    checks: dict[str, list[dict[str, Any]]] = {a.id: [] for a in accounts}
    batches = (
        (
            await db.execute(
                select(ImportBatch).where(
                    ImportBatch.user_id == user_id,
                    ImportBatch.status == BatchStatus.COMMITTED.value,
                    ImportBatch.account_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    bank_ids = {a.id for a in accounts if a.kind == "bank"}
    for batch in batches:  # a card has no balances: its CSV files prove nothing, its bills do
        if batch.account_id in bank_ids:
            checks[batch.account_id].append(_batch_check(batch))
    bills = (await db.execute(select(CardStatement).where(CardStatement.user_id == user_id))).scalars().all()
    for bill in bills:
        if bill.card_account_id in checks:
            checks[bill.card_account_id].append(_bill_check(bill))

    out = []
    for account in accounts:
        rows = sorted(checks[account.id], key=_sort_key, reverse=True)
        out.append(
            {
                "account_id": account.id,
                "name": account.name,
                "kind": account.kind,
                "currency": account.currency,
                "status": worst([r["status"] for r in rows]),
                "reconciled_through": account.reconciled_through,
                "statement_count": len(rows),
                "statements": rows[:limit],
            }
        )
    return out
