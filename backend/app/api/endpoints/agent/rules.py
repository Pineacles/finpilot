"""Agent API: categorization rules (a rule files matching lines under a category on import)."""

from fastapi import APIRouter, status

from app.api.endpoints.agent._common import Db, Paging, Read, Write
from app.schemas.agent import Page, RuleCreate, RuleOut, RuleUpdate, RuleWrite
from app.services import rules as rules_service
from app.services.agent import rule_ops
from app.services.agent.idempotency import run_once

router = APIRouter(tags=["agent-rules"])


@router.get("/rules", response_model=Page[RuleOut], summary="List categorization rules")
async def list_rules(ctx: Read, db: Db, page: Paging, include_deleted: bool = False) -> Page[RuleOut]:
    """Rules in priority order (lower number first), then creation, then id. A rule that timed out
    shows `enabled=false` with its `disabled_reason`; deleted rules are left out unless `include_deleted`."""
    rows, total = await rules_service.list_rules_page(
        db, ctx.user_id, limit=page.limit, offset=page.offset, include_deleted=include_deleted
    )
    return Page.of([rule_ops.view(rule, name) for rule, name in rows], total, page.limit, page.offset)


@router.post("/rules", response_model=RuleWrite, status_code=status.HTTP_201_CREATED, summary="Create a rule")
async def create_rule(body: RuleCreate, ctx: Write, db: Db) -> dict[str, object]:
    """Create a rule: lines whose `match_field` matches `pattern` (`contains`, `equals`, `prefix` or a
    limited `regex`) get `category_id` on later imports. Audited; returns an `undo_token` (see `POST /undo`); honours `Idempotency-Key`."""
    return await run_once(db, ctx, ctx.fingerprint(body), lambda: rule_ops.create(db, ctx.actor, body))


@router.patch("/rules/{rule_id}", response_model=RuleWrite, summary="Change a rule")
async def update_rule(rule_id: str, body: RuleUpdate, ctx: Write, db: Db) -> dict[str, object]:
    """Change fields of a rule; `enabled=true` brings back a deleted or timed-out rule. Audited."""
    return await run_once(
        db, ctx, ctx.fingerprint(body), lambda: rule_ops.update(db, ctx.actor, rule_id, body)
    )


@router.delete("/rules/{rule_id}", response_model=RuleWrite, summary="Delete a rule (soft)")
async def delete_rule(rule_id: str, ctx: Write, db: Db) -> dict[str, object]:
    """Switch a rule off and hide it (restore it with `PATCH enabled=true`). Nothing is removed."""
    return await run_once(
        db, ctx, ctx.fingerprint({"id": rule_id}), lambda: rule_ops.delete(db, ctx.actor, rule_id)
    )
