"""Server-side undo for agent changes to categories, transaction edits, rules and budgets.

A category the agent created is deleted again, but only while nothing refers to it.

A change that supports undo calls `record` with the before and after state of every row it changed
and returns the token. `undo` (the route `POST /api/agent/undo`) puts the `before` state back row by
row, but only for rows that still look exactly like the change left them (`after`): a row the user
(or anything else) changed since is refused and reported, never overwritten. A token works once,
expires after 24 hours and belongs to one user. Nothing commits here; `run_once` commits the
restore together with its audit rows.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import secrets
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.errors import Conflict, NotFound
from app.models.agent_key import AgentUndo
from app.models.categorization import CategorizationRule, Category, Merchant
from app.models.ledger import Transaction, TransactionSplit
from app.models.planning import Budget, RecurringExpense
from app.schemas.agent import UndoResult, UndoRow
from app.services import audit, rules
from app.services.actor import Actor

UNDO_HOURS = 24
TOKEN_PREFIX = "undo_"

TRANSACTION_FIELDS = (
    "category_id",
    "category_source",
    "category_confidence",
    "merchant",
    "notes",
    "notes_source",
)
CATEGORY_FIELDS = ("category_id", "category_source", "category_confidence")
RULE_FIELDS = (
    "match_field",
    "match_type",
    "pattern",
    "category_id",
    "account_id",
    "amount_min",
    "amount_max",
    "priority",
    "enabled",
    "disabled_reason",
)
BUDGET_FIELDS = ("name", "category_id", "amount", "currency", "period", "start_date", "end_date")
CATEGORY_STATE = ("name", "type", "parent_id", "icon")
_MONEY_FIELDS = {"amount_min", "amount_max", "category_confidence", "amount"}
_DATE_FIELDS = {"start_date", "end_date"}

TRANSACTION = "transaction"
RULE = "rule"
BUDGET = "budget"
CATEGORY = "category"
# The `after` of a budget the change deleted: undo then recreates it (same id) when it is still gone.
DELETED: dict[str, Any] = {"deleted": True}
_MODELS: dict[
    str, tuple[type[Transaction] | type[CategorizationRule] | type[Budget] | type[Category], tuple[str, ...]]
] = {
    TRANSACTION: (Transaction, TRANSACTION_FIELDS),
    RULE: (CategorizationRule, RULE_FIELDS),
    BUDGET: (Budget, BUDGET_FIELDS),
    CATEGORY: (Category, CATEGORY_STATE),
}
_AUDIT_ENTITY = {
    TRANSACTION: "transaction",
    RULE: "categorization_rule",
    BUDGET: "budget",
    CATEGORY: "category",
}
# What can still point at a category: (model, column). A category with any of these is in use.
_CATEGORY_USES: tuple[tuple[Any, Any], ...] = (
    (Transaction, Transaction.category_id),
    (TransactionSplit, TransactionSplit.category_id),
    (CategorizationRule, CategorizationRule.category_id),
    (Budget, Budget.category_id),
    (RecurringExpense, RecurringExpense.category_id),
    (Merchant, Merchant.default_category_id),
    (Category, Category.parent_id),
)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def state_of(entity_type: str, row: object, fields: Sequence[str] | None = None) -> dict[str, Any]:
    """The JSON-safe state of the fields an undo restores (exact: `category_source` and "no category" included)."""
    names = fields or _MODELS[entity_type][1]
    return audit.snapshot(row, names)


def entry(
    entity_type: str, entity_id: str, before: dict[str, Any] | None, after: dict[str, Any]
) -> dict[str, Any]:
    return {"entity_type": entity_type, "entity_id": entity_id, "before": before, "after": after}


def changed_entry(
    entity_type: str, entity_id: str, before: Mapping[str, Any], after: Mapping[str, Any]
) -> dict[str, Any]:
    """An entry of only the fields the change moved, so a later edit of an unrelated field does not block the undo."""
    names = [name for name in after if before.get(name) != after[name]]
    return entry(entity_type, entity_id, {n: before[n] for n in names}, {n: after[n] for n in names})


async def record(
    db: AsyncSession, actor: Actor, action: str, entries: Sequence[dict[str, Any]]
) -> str | None:
    """Store the before and after of one change and return its token (None when nothing changed)."""
    if not entries:
        return None
    token = TOKEN_PREFIX + secrets.token_hex(16)
    now = clock.utcnow()
    db.add(
        AgentUndo(
            user_id=actor.user_id,
            agent_key_id=actor.agent_key_id,
            token_hash=_hash(token),
            action=action,
            entries=list(entries),
            created_at=now,
            expires_at=now + dt.timedelta(hours=UNDO_HOURS),
        )
    )
    await db.flush()
    return token


def _value(name: str, raw: Any) -> Any:
    if raw is not None and name in _MONEY_FIELDS:
        return Decimal(raw)
    if raw is not None and name in _DATE_FIELDS:
        return dt.date.fromisoformat(raw)
    return raw


def _same(current: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
    return all(current.get(name) == value for name, value in expected.items())


async def _row(db: AsyncSession, entity_type: str, user_id: str, entity_id: str) -> Any:
    model = _MODELS[entity_type][0]
    return (
        await db.execute(select(model).where(model.id == entity_id, model.user_id == user_id))
    ).scalar_one_or_none()


def _restore(entity_type: str, row: Any, before: dict[str, Any] | None) -> None:
    if before is None:  # the change created this row: it is switched off and hidden, not removed
        if entity_type == RULE:
            row.enabled = False
            row.disabled_reason = rules.DELETED_BY_AGENT
        return
    for name, value in before.items():
        setattr(row, name, _value(name, value))


async def _undo_budget_delete(
    db: AsyncSession, actor: Actor, entity_id: str, before: dict[str, Any]
) -> UndoRow:
    """Bring back a budget the change deleted: only when it is still gone and its category still exists."""
    if await _row(db, BUDGET, actor.user_id, entity_id) is not None:
        return UndoRow(entity_type=BUDGET, id=entity_id, status="changed_since", fields=["deleted"])
    category_id = before.get("category_id")
    if category_id is not None:
        owned = await db.execute(
            select(Category.id).where(Category.id == category_id, Category.user_id == actor.user_id)
        )
        if owned.scalar_one_or_none() is None:
            return UndoRow(entity_type=BUDGET, id=entity_id, status="gone", fields=["category_id"])
    db.add(Budget(id=entity_id, user_id=actor.user_id, **{n: _value(n, v) for n, v in before.items()}))
    await db.flush()
    await audit.record_for_actor(
        db, actor, "budget.undo", entity_type="budget", entity_id=entity_id, before=None, after=before
    )
    return UndoRow(entity_type=BUDGET, id=entity_id, status="restored", fields=sorted(before))


async def _undo_category_create(
    db: AsyncSession, actor: Actor, row: Category, previous: dict[str, Any]
) -> UndoRow:
    """Delete a category the change created, but only while nothing refers to it (409, nothing changed)."""
    for model, column in _CATEGORY_USES:
        found = await db.execute(
            select(func.count()).select_from(model).where(model.user_id == actor.user_id, column == row.id)
        )
        if found.scalar_one():
            raise Conflict(
                f"The category '{row.name}' is in use (transactions, splits, rules, budgets or other "
                "categories refer to it), so it was not removed. Nothing changed."
            )
    await db.delete(row)
    await db.flush()
    await audit.record_for_actor(
        db, actor, "category.undo", entity_type="category", entity_id=row.id, before=previous, after=None
    )
    return UndoRow(entity_type=CATEGORY, id=row.id, status="removed", fields=sorted(previous))


async def _undo_entry(db: AsyncSession, actor: Actor, step: Mapping[str, Any]) -> UndoRow:
    entity_type, entity_id = str(step["entity_type"]), str(step["entity_id"])
    if entity_type == BUDGET and step["after"] == DELETED and step["before"] is not None:
        return await _undo_budget_delete(db, actor, entity_id, dict(step["before"]))
    row = await _row(db, entity_type, actor.user_id, entity_id)
    if row is None:
        return UndoRow(entity_type=entity_type, id=entity_id, status="gone")
    after: dict[str, Any] = dict(step["after"])
    now = state_of(entity_type, row, tuple(after))
    if not _same(now, after):
        changed = sorted(name for name, value in after.items() if now.get(name) != value)
        return UndoRow(entity_type=entity_type, id=entity_id, status="changed_since", fields=changed)
    before = step["before"]
    names = tuple(before) if before is not None else tuple(after)
    previous = state_of(entity_type, row, names)
    if before is None and entity_type == CATEGORY:
        return await _undo_category_create(db, actor, row, previous)
    if before is None and entity_type == BUDGET:  # the change created this budget: it is deleted again
        await db.delete(row)
        await db.flush()
        await audit.record_for_actor(
            db, actor, "budget.undo", entity_type="budget", entity_id=entity_id, before=previous, after=None
        )
        return UndoRow(entity_type=entity_type, id=entity_id, status="removed", fields=sorted(previous))
    _restore(entity_type, row, before)
    if entity_type == RULE:
        await rules.regate(db, actor.user_id, row, before or ())
    await db.flush()
    restored = state_of(entity_type, row, names)
    diff_before, diff_after = audit.changed(previous, restored)
    await audit.record_for_actor(
        db,
        actor,
        f"{entity_type}.undo",
        entity_type=_AUDIT_ENTITY[entity_type],
        entity_id=entity_id,
        before=diff_before,
        after=diff_after,
    )
    status = "removed" if before is None else "restored"
    return UndoRow(entity_type=entity_type, id=entity_id, status=status, fields=sorted(diff_after))


async def undo(db: AsyncSession, actor: Actor, token: str) -> UndoResult:
    """Take one change back. 404 for an unknown token (or another user's), 409 when it was used or expired."""
    record_row = (
        await db.execute(
            select(AgentUndo)
            .where(AgentUndo.token_hash == _hash(token), AgentUndo.user_id == actor.user_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if record_row is None:
        raise NotFound("Unknown undo token")
    if record_row.used_at is not None:
        raise Conflict("This undo token was already used")
    now = clock.utcnow()
    if record_row.expires_at <= now:
        raise Conflict(f"This undo token expired (undo works for {UNDO_HOURS} hours)")
    rows = [await _undo_entry(db, actor, step) for step in reversed(record_row.entries)]
    record_row.used_at = now
    await db.flush()
    return UndoResult(
        action=record_row.action,
        restored=sum(r.status in ("restored", "removed") for r in rows),
        refused=sum(r.status in ("changed_since", "gone") for r in rows),
        rows=rows,
    )
