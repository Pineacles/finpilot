"""Run the categorization chain again over lines it categorized itself.

When the chain improves (a new layer, a fixed one), the lines it filed earlier keep their old
category. `rerun` files them again. What a person decided is never touched: lines with a category
set by the user, the assistant or a trip stay, and so do lines of another kind than `regular`
(transfers, settlements). A line the chain can no longer place goes back to uncategorized, where
the rule suggestions pick it up: an honest "not known" is better than a wrong guess.

`rerun` returns what changed and, when applied, the state before, which `restore` puts back.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.categorization import Category
from app.models.enums import CategorySource
from app.models.ledger import Transaction
from app.services.categorization import Categorizer

KEPT_SOURCES = frozenset(
    {
        CategorySource.USER.value,
        CategorySource.AGENT.value,
        CategorySource.TRIP.value,
        CategorySource.AI.value,
    }
)
_CONF_Q = Decimal("0.001")
MAX_PASSES = 5


@dataclass(slots=True)
class Rerun:
    looked_at: int = 0
    changed: int = 0
    # (category before, category after) -> lines; names, "-" for none
    moves: Counter[tuple[str, str]] = field(default_factory=Counter)
    by_method: Counter[str] = field(default_factory=Counter)
    before: list[dict[str, Any]] = field(default_factory=list)  # the undo: one entry per changed line


async def rerun(db: AsyncSession, user_id: str, *, apply: bool) -> Rerun:
    names: dict[str, str] = {
        cid: name
        for cid, name in (
            await db.execute(select(Category.id, Category.name).where(Category.user_id == user_id))
        ).all()
    }
    rows = list(
        (
            await db.execute(
                select(Transaction)
                .where(
                    Transaction.user_id == user_id,
                    Transaction.status != "void",
                    Transaction.kind == "regular",
                )
                .order_by(Transaction.date, Transaction.id)
            )
        )
        .scalars()
        .all()
    )
    categorizer = await Categorizer.load(db, user_id)
    out = Rerun()
    todo = [
        row
        for row in rows
        if row.category_source not in KEPT_SOURCES
        # a category of unknown origin is treated as a person's choice
        and not (row.category_id is not None and row.category_source is None)
    ]
    out.looked_at = len(todo)
    # What each line was before, and what the chain says now. A line the card's category has just
    # placed is evidence for its merchant's other lines (history), so one pass can make the next
    # one find more: repeat until nothing moves. The session's savepoint keeps a dry run dry.
    original = {row.id: (row.category_id, row.category_source, row.category_confidence) for row in todo}
    methods: dict[str, str] = {}
    async with db.begin_nested() as trial:
        for _ in range(MAX_PASSES):
            moved = 0
            for row in todo:
                result = await categorizer.categorize(
                    db,
                    description=row.description,
                    amount=row.amount,
                    counterparty=row.counterparty_name or row.merchant_raw or "",
                    merchant_raw=row.merchant_raw,
                    counterparty_iban=row.counterparty_iban,
                    account_id=row.account_id,
                )
                methods[row.id] = result.method
                new_source = result.source if result.category_id else None
                if (row.category_id, row.category_source) == (result.category_id, new_source):
                    continue
                moved += 1
                row.category_id = result.category_id
                row.category_source = new_source
                row.category_confidence = (
                    Decimal(str(result.confidence)).quantize(_CONF_Q) if result.category_id else None
                )
            await db.flush()
            if moved == 0:
                break
        out.by_method = Counter(methods.values())
        for row in todo:
            was_id, was_source, was_conf = original[row.id]
            if (was_id, was_source) == (row.category_id, row.category_source):
                continue
            out.changed += 1
            if was_id != row.category_id:
                out.moves[(names.get(was_id or "", "-"), names.get(row.category_id or "", "-"))] += 1
            out.before.append(
                {
                    "id": str(row.id),
                    "category_id": str(was_id) if was_id else None,
                    "category_source": was_source,
                    "category_confidence": str(was_conf) if was_conf is not None else None,
                }
            )
        if not apply:
            out.before = []
            await trial.rollback()
    if not apply:
        for row in todo:
            await db.refresh(row)
    return out


async def restore(db: AsyncSession, user_id: str, before: list[dict[str, Any]]) -> int:
    """Put back the categories a rerun changed. A line someone has categorized since is left."""
    by_id = {entry["id"]: entry for entry in before}
    rows = (
        (
            await db.execute(
                select(Transaction).where(Transaction.user_id == user_id, Transaction.id.in_(list(by_id)))
            )
        )
        .scalars()
        .all()
    )
    done = 0
    for row in rows:
        if row.category_source in KEPT_SOURCES:
            continue
        entry = by_id[str(row.id)]
        row.category_id = entry["category_id"]
        row.category_source = entry["category_source"]
        conf = entry["category_confidence"]
        row.category_confidence = Decimal(conf) if conf is not None else None
        done += 1
    await db.flush()
    return done
