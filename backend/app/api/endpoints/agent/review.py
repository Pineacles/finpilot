"""Agent API: the review queue, resolving items, the monthly review and the statement reminders."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.endpoints.agent._common import Db, Paging, Read, Write, parse_month
from app.schemas.agent import AgentReviewItem, Page, ReviewResolve, ReviewResolved
from app.schemas.monthly_review import MonthlyReview, Reminder
from app.services import accounts as account_service
from app.services import review
from app.services.agent import review_ops
from app.services.agent.idempotency import run_once
from app.services.user_time import user_today

router = APIRouter(tags=["agent-review"])


class ReviewPage(Page[AgentReviewItem]):
    counts: dict[str, int]  # open items per kind (all kinds, whatever the filter)


@router.get("/review", response_model=ReviewPage, summary="The review queue")
async def get_review(
    ctx: Read,
    db: Db,
    page: Paging,
    kind: Annotated[str | None, Query(description="Only items of this kind")] = None,
) -> ReviewPage:
    """What needs a second look, in the order of the dashboard queue (kind, then newest first, ties by
    id). Each item lists its `actions`; the ones an assistant may take are resolved with
    `POST /review/{id}/resolve`, the others (accepting a difference, resolving a card bill) are the user's."""
    items, counts, total = await review.get_queue_page(
        db, ctx.user_id, kind=kind, limit=page.limit, offset=page.offset
    )
    currencies = await account_service.currency_map(db, ctx.user_id)
    shaped = [AgentReviewItem(**i.model_dump(), currency=currencies.get(i.account_id or "")) for i in items]
    base = Page.of(shaped, total, page.limit, page.offset)
    return ReviewPage(**base.model_dump(), counts=counts)


@router.get("/review/{item_id}", response_model=AgentReviewItem, summary="One review item")
async def get_review_item(item_id: str, ctx: Read, db: Db) -> AgentReviewItem:
    """One open item by its id, as `GET /review` lists it, without paging through the queue. 404 for an
    unknown id, an item that is resolved, or another user's (the three look the same)."""
    item = await review.get_item(db, ctx.user_id, item_id)
    currencies = await account_service.currency_map(db, ctx.user_id)
    return AgentReviewItem(**item.model_dump(), currency=currencies.get(item.account_id or ""))


@router.post("/review/{item_id}/resolve", response_model=ReviewResolved, summary="Resolve a review item")
async def resolve_item(item_id: str, body: ReviewResolve, ctx: Write, db: Db) -> dict[str, object]:
    """Take one review action on the item with this id: restore a deleted, expired or voided
    transaction, dismiss a duplicate or ambiguity flag, move an edited row to its booked twin, swap an
    ambiguous match, assign an account to or dismiss a notification. Audited; honours `Idempotency-Key`."""
    return await run_once(
        db,
        ctx,
        ctx.fingerprint(body),
        lambda: review_ops.resolve(db, ctx.actor, item_id, body),
    )


@router.get("/monthly-review", response_model=MonthlyReview, summary="Review of one month")
async def get_monthly_review(
    ctx: Read,
    db: Db,
    month: Annotated[str | None, Query(description="YYYY-MM; the current month when left out")] = None,
) -> MonthlyReview:
    """Totals, spending by category against the same month last year and the trailing three-month
    average, top merchants, unusual transactions (rule in the docs), budgets, subscriptions that are
    new, missing or changed, card owed and bill checks, silent live feeds and data quality. Every
    number carries a `filter` (query parameters for `GET /transactions`) or ids that reproduce it."""
    day = parse_month(month) if month else await user_today(db, ctx.user_id)
    return await review.monthly_review(db, ctx.user_id, day)


@router.get("/reminders", response_model=list[Reminder], summary="Statements to import")
async def get_reminders(ctx: Read, db: Db) -> list[Reminder]:
    """Accounts whose statement for the previous month is missing, from the user's
    `statement_reminder_day` (default 5). Empty before that day and once the statements are imported."""
    return await review.statement_reminders(db, ctx.user_id, await user_today(db, ctx.user_id))
