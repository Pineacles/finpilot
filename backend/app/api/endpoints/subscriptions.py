"""Subscriptions: recurring charges found in the signed-in user's transactions, and the owner's decisions.

Session only (an agent key cannot reach these routes). Every read and every decision is rate limited, a
decision writes an audit row, and nothing is read or written for any user but the signed-in one."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.core.ratelimit import SUBSCRIPTIONS_LIMIT, SUBSCRIPTIONS_WRITE_LIMIT, limiter
from app.models.enums import ActorKind
from app.models.user import User
from app.schemas.subscriptions import (
    SubscriptionDecision,
    SubscriptionOut,
    SubscriptionsResponse,
    SubscriptionTotal,
)
from app.services import audit, subscriptions

router = APIRouter(prefix="/api/dashboard/subscriptions", tags=["subscriptions"])


def _out(sub: subscriptions.Subscription) -> SubscriptionOut:
    return SubscriptionOut.model_validate(sub, from_attributes=True)


@router.get("", response_model=SubscriptionsResponse)
@limiter.limit(SUBSCRIPTIONS_LIMIT)
async def list_subscriptions(
    request: Request, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> SubscriptionsResponse:
    """Detected subscriptions with monthly and yearly cost, next expected charge and price changes."""
    subs = await subscriptions.list_subscriptions(db, user.id)
    return SubscriptionsResponse(
        subscriptions=[_out(s) for s in subs],
        totals=[
            SubscriptionTotal.model_validate(t, from_attributes=True) for t in subscriptions.totals(subs)
        ],
    )


@router.post("/decision", response_model=SubscriptionOut)
@limiter.limit(SUBSCRIPTIONS_WRITE_LIMIT)
async def decide(
    request: Request,
    body: SubscriptionDecision,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SubscriptionOut:
    """Confirm, ignore or mark a subscription cancelled (`suggested` takes the decision back)."""
    try:
        sub = await subscriptions.set_status(db, user.id, body.key, body.status, body.cancelled_on)
    except subscriptions.SubscriptionNotFoundError:
        raise HTTPException(status_code=404, detail="Subscription not found") from None
    await audit.record(
        db,
        action="subscription.decision",
        actor_kind=ActorKind.USER,
        user_id=user.id,
        actor_email=user.email,
        entity_type="subscription",
        after={
            "key": body.key,
            "status": body.status,
            "cancelled_on": body.cancelled_on.isoformat() if body.cancelled_on else None,
        },
    )
    await db.commit()
    return _out(sub)
