"""Agent writes on budgets: a preview that computes the diff and an apply that writes exactly that diff.

How it stays safe, because the caller is an assistant that acts on a person's yes:

- `preview` writes nothing. It resolves every line against the user's own budgets and categories
  (names to ids, a budget the line targets, what it is now) and returns before and after per line;
- the `diff_hash` is a sha256 over the user id and every resolved line, INCLUDING the amounts the
  lines start from. `apply` recomputes the diff from the current state and refuses (409) unless the
  hash is the same, so what is written is exactly what was shown, for this user, and a budget that
  changed in between makes the preview stale instead of being overwritten;
- apply locks the user's budget rows, writes everything in the caller's transaction (`run_once`
  commits it with the stored answer, or rolls all of it back), writes one audit row per change and
  records one undo token for the whole call;
- a line names its budget by id, category id, category name or "overall"; anything unknown, ambiguous
  or repeated is a line error and blocks the whole apply (all or nothing).

The budget model is the dashboard's (`models.planning.Budget`): a name, an optional category, an
amount per period (weekly, monthly, yearly), a start date and an optional end date. It has no
per-month amounts, so a line changes the budget itself.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, Unprocessable
from app.core.money import ZERO, quantize_to
from app.models.categorization import Category
from app.models.planning import Budget
from app.schemas.agent import (
    BudgetApplyRequest,
    BudgetApplyResult,
    BudgetChange,
    BudgetDiffLine,
    BudgetPreview,
    BudgetPreviewRequest,
    BudgetTotal,
)
from app.services import audit
from app.services.actor import Actor
from app.services.agent import undo
from app.services.user_time import get_base_currency, user_today

HASH_VERSION = 1
BUDGET_FIELDS = ("name", "category_id", "amount", "currency", "period", "start_date", "end_date")
EDIT_FIELDS = ("name", "amount", "period")
MESSAGE_LINES = 10  # line errors named in a refusal
_MONTHLY_FACTOR = {
    "monthly": Decimal(1),
    "weekly": Decimal(52) / Decimal(12),
    "yearly": Decimal(1) / Decimal(12),
}


def _monthly(amount: Decimal, period: str) -> Decimal:
    return amount * _MONTHLY_FACTOR[period]


def _line(change_index: int, **fields: Any) -> dict[str, Any]:
    return {"index": change_index, **fields}


class _State:
    """The user's budgets and categories, loaded once for one preview or apply."""

    def __init__(
        self, budgets: list[Budget], categories: list[Category], base_currency: str, today: dt.date
    ) -> None:
        self.budgets = budgets
        self.by_id = {b.id: b for b in budgets}
        self.categories = {c.id: c for c in categories}
        self.base_currency = base_currency
        self.today = today

    def category_ids_named(self, name: str) -> list[str]:
        wanted = name.strip().casefold()
        return [c.id for c in self.categories.values() if c.name.strip().casefold() == wanted]


async def _load(db: AsyncSession, user_id: str, *, lock: bool) -> _State:
    query = select(Budget).where(Budget.user_id == user_id).order_by(Budget.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    budgets = list((await db.execute(query)).scalars())
    categories = list((await db.execute(select(Category).where(Category.user_id == user_id))).scalars())
    return _State(budgets, categories, await get_base_currency(db, user_id), await user_today(db, user_id))


def _resolve(state: _State, change: BudgetChange) -> tuple[list[Budget], str | None, str | None, str | None]:
    """(matching budgets, category id the line means, period it means, error). A `budget_id` line
    targets that budget whatever its period."""
    if change.budget_id is not None:
        budget = state.by_id.get(change.budget_id)
        if budget is None:
            return [], None, None, "no such budget"
        return [budget], budget.category_id, budget.period, None
    category_id: str | None = None
    if change.category_id is not None:
        if change.category_id not in state.categories:
            return [], None, None, "no such category"
        category_id = change.category_id
    elif change.category is not None:
        found = state.category_ids_named(change.category)
        if not found:
            return [], None, None, "no category with that name"
        if len(found) > 1:
            return [], None, None, "several categories have that name: use category_id"
        category_id = found[0]
    period = change.period or "monthly"
    matches = [b for b in state.budgets if b.category_id == category_id and b.period == period]
    return matches, category_id, period, None


def _plan(state: _State, changes: list[BudgetChange]) -> list[dict[str, Any]]:
    """Resolve every line to one outcome. Pure: reads `state`, writes nothing."""
    lines: list[dict[str, Any]] = []
    used_budgets: dict[str, int] = {}
    used_new: dict[tuple[str | None, str], int] = {}
    for i, change in enumerate(changes):
        matches, category_id, period, error = _resolve(state, change)
        category = state.categories.get(category_id) if category_id else None
        base = {
            "category_id": category_id,
            "category_name": category.name if category else None,
            "period": period,
        }
        if error is None and len(matches) > 1:
            error = "several budgets match: use budget_id"
        if error is None and change.op == "delete" and not matches:
            error = "no such budget to delete"
        if error is None and matches:
            earlier = used_budgets.get(matches[0].id)
            if earlier is not None:
                error = f"the same budget as line {earlier}"
            else:
                used_budgets[matches[0].id] = i
        if error is None and not matches:
            key = (category_id, period or "monthly")
            earlier = used_new.get(key)
            if earlier is not None:
                error = f"the same new budget as line {earlier}"
            else:
                used_new[key] = i
        if error is not None:
            lines.append(_line(i, action="error", error=error, **base))
            continue
        if change.op == "delete":
            b = matches[0]
            lines.append(
                _line(
                    i,
                    action="delete",
                    budget_id=b.id,
                    name=b.name,
                    currency=b.currency,
                    before=b.amount,
                    after=None,
                    before_name=b.name,
                    before_period=b.period,
                    **{**base, "period": b.period},
                )
            )
        elif not matches:
            name = change.name or (category.name if category else "Overall")
            lines.append(
                _line(
                    i,
                    action="create",
                    budget_id=None,
                    name=name,
                    currency=state.base_currency,
                    before=None,
                    after=change.amount,
                    **base,
                )
            )
        else:
            b = matches[0]
            new_name = change.name or b.name
            new_period = change.period if (change.budget_id is not None and change.period) else b.period
            assert change.amount is not None
            same = (change.amount, new_name, new_period) == (b.amount, b.name, b.period)
            lines.append(
                _line(
                    i,
                    action="unchanged" if same else "update",
                    budget_id=b.id,
                    name=new_name,
                    currency=b.currency,
                    before=b.amount,
                    after=change.amount,
                    before_name=b.name,
                    before_period=b.period,
                    **{**base, "period": new_period},
                )
            )
    return lines


def _totals(state: _State, lines: list[dict[str, Any]]) -> list[BudgetTotal]:
    before: dict[str, Decimal] = {}
    for b in state.budgets:
        before[b.currency] = before.get(b.currency, ZERO) + _monthly(b.amount, b.period)
    after = dict(before)
    for ln in lines:
        if ln["action"] in ("error", "unchanged"):
            continue
        cur = ln["currency"]
        if ln["action"] in ("update", "delete"):
            old = state.by_id[ln["budget_id"]]
            after[cur] = after.get(cur, ZERO) - _monthly(old.amount, old.period)
        if ln["action"] in ("create", "update"):
            after[cur] = after.get(cur, ZERO) + _monthly(ln["after"], ln["period"])
    return [
        BudgetTotal(
            currency=cur,
            before=quantize_to(before.get(cur, ZERO), "0.01"),
            after=quantize_to(after[cur], "0.01"),
            change=quantize_to(after[cur] - before.get(cur, ZERO), "0.01"),
        )
        for cur in sorted(after)
    ]


def _diff_hash(user_id: str, lines: list[dict[str, Any]]) -> str:
    """sha256 over the user and every resolved line with the amounts it starts from and ends at."""
    payload = {
        "v": HASH_VERSION,
        "user_id": user_id,
        "lines": [
            {
                "action": ln["action"],
                "budget_id": ln.get("budget_id"),
                "category_id": ln.get("category_id"),
                "name": ln.get("name"),
                "period": ln.get("period"),
                "currency": ln.get("currency"),
                "before": None if ln.get("before") is None else str(ln["before"]),
                "after": None if ln.get("after") is None else str(ln["after"]),
                "before_name": ln.get("before_name"),
                "before_period": ln.get("before_period"),
            }
            for ln in lines
        ],
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _errors(lines: list[dict[str, Any]]) -> list[str]:
    return [f"line {ln['index']}: {ln['error']}" for ln in lines if ln["action"] == "error"]


async def preview(db: AsyncSession, user_id: str, body: BudgetPreviewRequest) -> BudgetPreview:
    """The diff the changes would make. Writes nothing."""
    state = await _load(db, user_id, lock=False)
    lines = _plan(state, body.changes)
    errors = _errors(lines)
    return BudgetPreview(
        lines=[BudgetDiffLine(**ln) for ln in lines],
        totals=_totals(state, lines),
        errors=errors,
        diff_hash=None if errors else _diff_hash(user_id, lines),
    )


def _state_of(row: Budget) -> dict[str, Any]:
    return undo.state_of(undo.BUDGET, row, BUDGET_FIELDS)


async def apply(db: AsyncSession, actor: Actor, body: BudgetApplyRequest) -> BudgetApplyResult:
    """Write the diff the caller was shown. Nothing commits here; `run_once` does."""
    state = await _load(db, actor.user_id, lock=True)
    lines = _plan(state, body.changes)
    errors = _errors(lines)
    if errors:
        shown = "; ".join(errors[:MESSAGE_LINES])
        raise Unprocessable(f"The changes cannot be applied ({len(errors)} errors): {shown}")
    if not hmac.compare_digest(_diff_hash(actor.user_id, lines), body.diff_hash):
        raise Conflict(
            "The diff_hash does not match: the changes or the budgets differ from the preview. Preview again"
        )
    totals = _totals(state, lines)
    entries: list[dict[str, Any]] = []
    audit_ids: list[int] = []
    counts = {"create": 0, "update": 0, "delete": 0, "unchanged": 0}
    for ln in lines:
        counts[ln["action"]] += 1
        action = ln["action"]
        if action == "unchanged":
            continue
        if action == "create":
            row = Budget(
                user_id=actor.user_id,
                name=ln["name"],
                category_id=ln["category_id"],
                amount=ln["after"],
                currency=ln["currency"],
                period=ln["period"],
                start_date=state.today.replace(day=1),
                end_date=None,
            )
            db.add(row)
            await db.flush()
            ln["budget_id"] = row.id
            after = _state_of(row)
            entries.append(undo.entry(undo.BUDGET, row.id, None, after))
            diff_before, diff_after = None, after
        elif action == "update":
            row = state.by_id[ln["budget_id"]]
            before = undo.state_of(undo.BUDGET, row, EDIT_FIELDS)
            row.name, row.amount, row.period = ln["name"], ln["after"], ln["period"]
            await db.flush()
            after = undo.state_of(undo.BUDGET, row, EDIT_FIELDS)
            diff_before, diff_after = audit.changed(before, after)
            entries.append(undo.changed_entry(undo.BUDGET, row.id, before, after))
        else:
            row = state.by_id[ln["budget_id"]]
            diff_before, diff_after = _state_of(row), None
            entries.append(undo.entry(undo.BUDGET, row.id, diff_before, undo.DELETED))
            await db.delete(row)
            await db.flush()
        if body.note:
            diff_after = {**(diff_after or {}), "note": body.note}
        record = await audit.record_for_actor(
            db,
            actor,
            f"budget.{action}",
            entity_type="budget",
            entity_id=ln["budget_id"],
            before=diff_before,
            after=diff_after,
        )
        audit_ids.append(record.id)
    token = await undo.record(db, actor, "budget.change", entries)
    return BudgetApplyResult(
        created=counts["create"],
        updated=counts["update"],
        deleted=counts["delete"],
        unchanged=counts["unchanged"],
        lines=[BudgetDiffLine(**ln) for ln in lines],
        totals=totals,
        audit_ids=audit_ids,
        undo_token=token,
    )
