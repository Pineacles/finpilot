"""Per-user calendar helpers: "today" in the user's own timezone."""

from datetime import date
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import today, tz_from_name
from app.core.money import default_currency
from app.models.user import User


async def user_timezone(db: AsyncSession, user_id: str) -> ZoneInfo:
    """The user's timezone, or the app default when the user or zone is unknown."""
    name = (await db.execute(select(User.timezone).where(User.id == user_id))).scalar_one_or_none()
    return tz_from_name(name)


async def get_base_currency(db: AsyncSession, user_id: str) -> str:
    """The user's base currency (cash and totals are denominated in it)."""
    result = await db.execute(select(User.base_currency).where(User.id == user_id))
    return result.scalar_one_or_none() or default_currency()


async def user_today(db: AsyncSession, user_id: str) -> date:
    """Today's date in the user's timezone."""
    return today(await user_timezone(db, user_id))
