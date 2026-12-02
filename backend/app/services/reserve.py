"""Cash reserve: how many months of usual spending the cash on the bank accounts would cover."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to
from app.services import baseline, settings

KEY = "cash_reserve_target_months"
DEFAULT_TARGET = Decimal(3)
MAX_TARGET = Decimal(120)


def months_of_reserve(cash: Decimal, spending: Decimal) -> Decimal | None:
    if spending <= 0:
        return None
    return quantize_to(max(cash, ZERO) / spending, "0.1")


def state(months: Decimal | None, target: Decimal) -> str:
    """low: under half the target; building: on the way; reached: at or above it."""
    if months is None:
        return "unknown"
    if months >= target:
        return "reached"
    return "building" if months >= target / 2 else "low"


def parse_target(text: str) -> Decimal:
    text = text.strip()
    if not text:
        return DEFAULT_TARGET
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("The target must be a number of months") from exc
    if not value.is_finite() or value <= 0 or value > MAX_TARGET:
        raise ValueError("The target must be more than 0 and at most 120 months")
    return quantize_to(value, "0.1")


async def get_target(db: AsyncSession, user_id: str) -> Decimal:
    try:
        return parse_target(await settings.get_setting(db, user_id, KEY))
    except ValueError:
        return DEFAULT_TARGET


async def set_target(db: AsyncSession, user_id: str, months: Decimal) -> None:
    await settings.set_setting(db, user_id, KEY, str(parse_target(str(months))))


async def overview(db: AsyncSession, user_id: str) -> dict:
    base = await baseline.compute(db, user_id)
    target = await get_target(db, user_id)
    months = months_of_reserve(base.cash, base.spending)
    return {
        "cash": base.cash,
        "spending": base.spending,
        "months": months,
        "target_months": target,
        "target_amount": quantize_to(target * base.spending, "0.01"),
        "state": state(months, target),
    }
