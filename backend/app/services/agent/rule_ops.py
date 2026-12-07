"""Agent writes on categorization rules (create, change, soft-delete) with their audit rows.

Like the other agent writes nothing commits here. A deleted rule is only switched off and marked
(`rules.soft_delete_rule`); `PATCH` with `enabled=true` restores it.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.categorization import CategorizationRule, Category
from app.models.enums import RuleAuthor
from app.schemas.agent import RuleCreate, RuleOut, RuleUpdate, RuleWrite
from app.services import audit, rule_gate, rules
from app.services.actor import Actor
from app.services.agent import undo
from app.services.ownership import get_owned

FIELDS = (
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


def view(rule: CategorizationRule, category_name: str | None) -> RuleOut:
    return RuleOut.model_validate(
        {
            **{f: getattr(rule, f) for f in RuleOut.model_fields if f not in ("category_name", "problems")},
            "category_name": category_name,
            "problems": [
                p.message for p in rule_gate.pattern_problems(rule.match_field, rule.match_type, rule.pattern)
            ],
        }
    )


async def _written(
    db: AsyncSession, actor: Actor, rule: CategorizationRule, action: str, steps: list[dict[str, Any]]
) -> RuleWrite:
    """The rule view plus the token that takes this write back."""
    out = view(rule, await _category_name(db, actor.user_id, rule))
    return RuleWrite(**out.model_dump(), undo_token=await undo.record(db, actor, action, steps))


async def _category_name(db: AsyncSession, user_id: str, rule: CategorizationRule) -> str | None:
    if rule.category_id is None:
        return None
    category = await db.get(Category, rule.category_id)
    return category.name if category is not None and category.user_id == user_id else None


async def create(db: AsyncSession, actor: Actor, body: RuleCreate) -> RuleWrite:
    rule = await rules.create_rule(
        db,
        actor.user_id,
        match_field=body.match_field,
        match_type=body.match_type,
        pattern=body.pattern,
        category_id=body.category_id,
        account_id=body.account_id,
        amount_min=body.amount_min,
        amount_max=body.amount_max,
        priority=body.priority,
        created_by=RuleAuthor.AGENT.value,
    )
    await audit.record_for_actor(
        db,
        actor,
        "rule.create",
        entity_type="categorization_rule",
        entity_id=rule.id,
        after=audit.snapshot(rule, FIELDS[:8]),
    )
    step = undo.entry(undo.RULE, rule.id, None, undo.state_of(undo.RULE, rule))
    return await _written(db, actor, rule, "rule.create", [step])


async def update(db: AsyncSession, actor: Actor, rule_id: str, body: RuleUpdate) -> RuleWrite:
    current = await get_owned(db, CategorizationRule, actor.user_id, rule_id)
    before = audit.snapshot(current, FIELDS)
    rule = await rules.update_rule(
        db, actor.user_id, rule_id, body.model_dump(exclude_unset=True), by_agent=True
    )
    diff_before, diff_after = audit.changed(before, audit.snapshot(rule, FIELDS))
    if diff_after:
        await audit.record_for_actor(
            db,
            actor,
            "rule.update",
            entity_type="categorization_rule",
            entity_id=rule.id,
            before=diff_before,
            after=diff_after,
        )
    steps = (
        [undo.changed_entry(undo.RULE, rule.id, before, audit.snapshot(rule, FIELDS))] if diff_after else []
    )
    return await _written(db, actor, rule, "rule.update", steps)


async def delete(db: AsyncSession, actor: Actor, rule_id: str) -> RuleWrite:
    current = await get_owned(db, CategorizationRule, actor.user_id, rule_id)
    before = audit.snapshot(current, FIELDS)
    rule = await rules.soft_delete_rule(db, actor.user_id, rule_id)
    diff_before, diff_after = audit.changed(before, audit.snapshot(rule, FIELDS))
    await audit.record_for_actor(
        db,
        actor,
        "rule.delete",
        entity_type="categorization_rule",
        entity_id=rule.id,
        before={**diff_before, "pattern": rule.pattern},
        after=diff_after,
    )
    step = undo.changed_entry(undo.RULE, rule.id, before, audit.snapshot(rule, FIELDS))
    return await _written(db, actor, rule, "rule.delete", [step])
