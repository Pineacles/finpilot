"""Which account does a live event belong to (plan B.4 step 2).

Order: the card's last four digits, then the account label the notification names, then the single
account of the connector's institution and kind. An event that none of these places UNAMBIGUOUSLY
is not routed: it is never guessed. A named identifier that no account carries only falls back to
the single account of the kind when that account does not contradict it (it has no identifier of
that type set); an account that carries a different one is the wrong account.

This is separate from `routing.find_account` (statements), which raises on ambiguity and looks
up by IBAN first.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import LiveConnector, LiveEvent
from app.models.account import Account

LABEL_MAX = 64


@dataclass(frozen=True, slots=True)
class RouteResult:
    account: Account | None
    # "card_last4" | "label" | "single_account" | "ambiguous" | "unknown" | "currency_mismatch"
    # (account placed, event in another currency, only with `allow_foreign`: "foreign_currency")
    reason: str


async def _by(db: AsyncSession, user_id: str, *conditions: object) -> list[Account]:
    result = await db.execute(
        select(Account)
        .where(Account.user_id == user_id, Account.archived_at.is_(None), *conditions)  # type: ignore[arg-type]
        .order_by(Account.created_at, Account.id)
    )
    return list(result.scalars().all())


async def route_event(
    db: AsyncSession,
    user_id: str,
    connector: LiveConnector,
    event: LiveEvent,
    *,
    allow_foreign: bool = False,
) -> RouteResult:
    """The account for `event`, or `RouteResult(None, reason)` when it cannot be placed.

    With `allow_foreign` an account that matches in every way except the event's currency is still
    returned (reason "foreign_currency"): the caller converts the amount instead of refusing."""
    kind = Account.kind == connector.account_kind.value
    institution = connector.institution.lower() if connector.institution else None
    same_house = (Account.institution.is_(None)) | (Account.institution == institution)

    if event.card_last4:
        found = await _by(db, user_id, Account.card_last4 == event.card_last4)
        if len(found) == 1:
            return _checked(found[0], event, "card_last4", allow_foreign)

    if event.account_label:
        label = event.account_label.strip()[:LABEL_MAX]
        found = await _by(db, user_id, func.lower(Account.external_label) == label.lower())
        if len(found) == 1:
            return _checked(found[0], event, "label", allow_foreign)
        if len(found) > 1:
            return RouteResult(None, "ambiguous")

    candidates = await _by(db, user_id, kind, same_house)
    if len(candidates) != 1:
        return RouteResult(None, "ambiguous" if candidates else "unknown")
    only = candidates[0]
    if _contradicts(only, event):
        return RouteResult(None, "unknown")
    return _checked(only, event, "single_account", allow_foreign)


def _contradicts(account: Account, event: LiveEvent) -> bool:
    """The only candidate account carries a different identifier than the one the event names."""
    if event.card_last4 and account.card_last4 and account.card_last4 != event.card_last4:
        return True
    return bool(
        event.account_label
        and account.external_label
        and account.external_label.strip().lower() != event.account_label.strip().lower()
    )


def _checked(account: Account, event: LiveEvent, reason: str, allow_foreign: bool = False) -> RouteResult:
    """A routed account must agree with the event's currency unless the caller converts."""
    if event.currency and event.currency.upper() != account.currency.upper():
        return (
            RouteResult(account, "foreign_currency")
            if allow_foreign
            else RouteResult(None, "currency_mismatch")
        )
    return RouteResult(account, reason)
