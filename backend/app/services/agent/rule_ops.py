"""Agent writes on categorization rules (create, change, soft-delete) with their audit rows.

Like the other agent writes nothing commits here. A deleted rule is only switched off and marked
(`rules.soft_delete_rule`); `PATCH` with `enabled=true` restores it.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.categorization import CategorizationRule, Category
from app.models.enums import RuleAuthor
from app.schemas.agent import RuleCreate, RuleOut, RuleUpdate
from app.services import audit, rules
from app.services.actor import Actor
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
            **{f: getattr(rule, f) for f in RuleOut.model_fields if f != "category_name"},
            "category_name": category_name,
        }
    )


async def _category_name(db: AsyncSession, user_id: str, rule: CategorizationRule) -> str | None:
    if rule.category_id is None:
        return None
    category = await db.get(Category, rule.category_id)
    return category.name if category is not None and category.user_id == user_id else None


async def create(db: AsyncSession, actor: Actor, body: RuleCreate) -> RuleOut:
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
    return view(rule, await _category_name(db, actor.user_id, rule))


async def update(db: AsyncSession, actor: Actor, rule_id: str, body: RuleUpdate) -> RuleOut:
    current = await get_owned(db, CategorizationRule, actor.user_id, rule_id)
    before = audit.snapshot(current, FIELDS)
    rule = await rules.update_rule(db, actor.user_id, rule_id, body.model_dump(exclude_unset=True))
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
    return view(rule, await _category_name(db, actor.user_id, rule))


async def delete(db: AsyncSession, actor: Actor, rule_id: str) -> RuleOut:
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
    return view(rule, await _category_name(db, actor.user_id, rule))
