"""Agent API: categorization rules (a rule files matching lines under a category on import)."""

from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.endpoints.agent._common import Db, Paging, Read, Write
from app.schemas.agent import Page, RuleCreate, RuleOut, RuleUpdate, RuleWrite
from app.schemas.rule_tools import (
    ApplyRequest,
    ApplyResult,
    RuleDraft,
    RulePreview,
    RulePreviewRequest,
    RuleSuggestions,
)
from app.services import rule_preview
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


@router.post(
    "/rules/preview",
    response_model=RulePreview,
    summary="What a rule would catch (read only)",
)
async def preview_rule(body: RulePreviewRequest, ctx: Read, db: Db) -> RulePreview:
    """Run a draft rule (or a saved one by `rule_id`) over the old lines and count what it would
    catch: `uncategorized`, `auto_categorized` (a rule, the merchant database, history or a model
    chose it) and `hand_set` (a person chose it: NEVER changed), with a sample of each and the
    receivers it matches. `allowed` is false when the strict gate would refuse to save it (a payment
    channel such as TWINT, a list with `|`, or more than `max_counterparties` different receivers).
    With `category_id` the answer carries a `diff_hash`: apply the saved rule with it. Changes nothing."""
    draft, category_id = await _draft_of(db, ctx.user_id, body)
    return await rule_preview.preview(
        db,
        ctx.user_id,
        draft,
        category_id=category_id,
        include_auto=body.include_auto,
        sample=body.sample,
    )


@router.get(
    "/rules/suggestions",
    response_model=RuleSuggestions,
    summary="Proposed rules for the uncategorized lines (read only)",
)
async def suggest_rules(
    ctx: Read,
    db: Db,
    limit: Annotated[int, Query(ge=1, le=100, description="Receivers per page")] = 20,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    min_rows: Annotated[int, Query(ge=1, le=1000, description="Only receivers with this many lines")] = 1,
) -> RuleSuggestions:
    """The uncategorized lines grouped by receiver, biggest first, one proposed strict rule each
    with its preview. The category comes from the merchant database and from lines of the same
    receiver the user categorized by hand; when neither is clear the proposal says `unsure` and
    names no category (never a guess). Lines without any receiver name are only counted. Changes nothing."""
    return await rule_preview.suggest(db, ctx.user_id, limit=limit, offset=offset, min_rows=min_rows)


@router.post("/rules/{rule_id}/apply", response_model=ApplyResult, summary="Apply a saved rule to old lines")
async def apply_rule(rule_id: str, body: ApplyRequest, ctx: Write, db: Db) -> dict[str, object]:
    """Step after saving: file the old uncategorized (and, with `include_auto`, auto-categorized)
    lines the rule matches under its category. Needs the `diff_hash` of the preview that was shown
    (409 when anything changed since). Hand-set categories are never changed. Audited per line
    (`transaction.rule_apply`); the answer carries an `undo_token` for `POST /undo`; honours `Idempotency-Key`."""
    return await run_once(
        db,
        ctx,
        ctx.fingerprint({"id": rule_id, **body.model_dump()}),
        lambda: rule_preview.apply_rule(
            db, ctx.actor, rule_id, diff_hash=body.diff_hash, include_auto=body.include_auto
        ),
    )


async def _draft_of(db: AsyncSession, user_id: str, body: RulePreviewRequest) -> tuple[RuleDraft, str | None]:
    if body.rule_id is not None:
        draft, rule = await rule_preview.draft_of_rule(db, user_id, body.rule_id)
        return draft, body.category_id or rule.category_id
    assert body.pattern is not None
    match_type = body.match_type or "equals"
    rules_service.refuse_regex(match_type)
    rules_service.validate_pattern(match_type, body.pattern)
    return (
        RuleDraft(
            match_field=body.match_field or "counterparty_name",
            match_type=match_type,
            pattern=body.pattern,
            account_id=body.account_id,
            amount_min=body.amount_min,
            amount_max=body.amount_max,
        ),
        body.category_id,
    )
