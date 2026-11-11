"""Categorize the rows an import wrote (plan C.3, after `apply`).

The rule chain runs over new rows and over merged rows that carry no user or agent category.
The optional AI step runs only when `use_ai` is set and the user configured a backend; it sees
only the uncategorized rows of this import and can only write to them (`apply_results`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.ingest.report import LogEntry
from app.models.enums import CategorySource
from app.models.ledger import Transaction
from app.services import ai_categorize, rules
from app.services.categorization import Categorizer

PROTECTED_SOURCES = frozenset({CategorySource.USER.value, CategorySource.AGENT.value})
MERCHANT_MAX = 255
PLACEHOLDER_MERCHANTS = frozenset({"", "pending", "unknown"})  # names that mean "not known yet"
_CONF_Q = Decimal("0.001")


@dataclass(slots=True)
class CategorizeOutcome:
    categorized: int = 0
    uncategorized: int = 0
    by_method: dict[str, int] = field(default_factory=dict)
    log: list[LogEntry] = field(default_factory=list)


def _confidence(value: float) -> Decimal:
    return Decimal(str(value)).quantize(_CONF_Q)


async def _chain(
    db: AsyncSession,
    user_id: str,
    rows: Sequence[Transaction],
    keep_merchant: set[str],
    out: CategorizeOutcome,
) -> None:
    categorizer = await Categorizer.load(db, user_id)
    for row in rows:
        if row.category_source in PROTECTED_SOURCES:
            continue
        result = await categorizer.categorize(
            db,
            description=row.description,
            amount=row.amount,
            counterparty=row.counterparty_name or row.merchant_raw or "",
            merchant_raw=row.merchant_raw,
            counterparty_iban=row.counterparty_iban,
            account_id=row.account_id,
        )
        if row.id not in keep_merchant:
            row.merchant = (result.merchant or row.merchant)[:MERCHANT_MAX]
        if result.merchant_id:
            row.merchant_id = result.merchant_id
        row.category_id = result.category_id
        row.category_source = result.source if result.category_id else None
        row.category_confidence = _confidence(result.confidence) if result.category_id else None
        if result.kind:
            row.kind = result.kind
        out.by_method[result.method] = out.by_method.get(result.method, 0) + 1
    rules.record_hits(list({r.id: r for r in categorizer.hits}.values()))


async def _ai(db: AsyncSession, user_id: str, rows: Sequence[Transaction], out: CategorizeOutcome) -> None:
    open_rows = [r for r in rows if r.category_id is None]
    if not open_rows:
        return
    config = await ai_categorize.load_ai_config(db, user_id)
    if not config.enabled:
        out.log.append(LogEntry(msg="AI categorization is not configured: skipped"))
        return
    groups: dict[str, list[Transaction]] = {}
    for row in open_rows:
        groups.setdefault(row.merchant.lower(), []).append(row)
    representatives: list[dict[str, Any]] = [
        {"id": g[0].id, "description": g[0].description, "amount": g[0].amount, "merchant": g[0].merchant}
        for g in groups.values()
    ]
    results, errors = await ai_categorize.batch_categorize_with_ai(db, user_id, representatives)
    for message in errors:
        out.log.append(LogEntry(msg=f"AI error: {message}", detail="error"))
    by_rep = {r["id"]: r for r in results}
    expanded: list[dict[str, Any]] = []
    for group in groups.values():
        answer = by_rep.get(group[0].id)
        if answer is None:
            continue
        expanded.extend(
            {
                "id": row.id,
                "category_id": answer.get("category_id"),
                "confidence": answer.get("confidence", 0),
            }
            for row in group
        )
    changed = await ai_categorize.apply_results(
        db,
        user_id,
        expanded,
        allowed_ids=[r.id for r in open_rows],
        min_confidence=ai_categorize.MIN_IMPORT_CONFIDENCE,
    )
    out.by_method["ai"] = len(changed)
    out.log.append(LogEntry(msg=f"AI categorization: {len(changed)} of {len(open_rows)} rows placed"))


async def run(
    db: AsyncSession,
    user_id: str,
    inserted: Sequence[Transaction],
    merged: Sequence[Transaction] = (),
    *,
    use_ai: bool = False,
) -> CategorizeOutcome:
    """Categorize the rows of one import and return the counts.

    `merged` rows were pending rows upgraded in place: a real display name is kept (the user may
    have renamed it), a placeholder such as "Pending" is replaced, and their category is only recomputed when no user or agent set it.
    All rows must belong to `user_id`; any other row is ignored.
    """
    out = CategorizeOutcome()
    rows = [r for r in (*inserted, *merged) if r.user_id == user_id]
    keep_merchant = {r.id for r in merged if r.merchant.strip().lower() not in PLACEHOLDER_MERCHANTS}
    await _chain(db, user_id, rows, keep_merchant, out)
    if use_ai:
        await _ai(db, user_id, rows, out)
    out.categorized = sum(1 for r in rows if r.category_id is not None)
    out.uncategorized = len(rows) - out.categorized
    return out
