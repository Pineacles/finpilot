"""Helpers for creating the user rows that foreign keys point at."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User


async def ensure_user(db: AsyncSession, user_id: str) -> User:
    """Return the user with this id, creating a minimal row if absent."""
    existing = await db.get(User, user_id)
    if existing is not None:
        return existing
    row = User(
        id=user_id,
        email=f"{user_id}@example.test",
        password_hash="!",
        api_key=f"sha256:{user_id}",
        display_name=user_id,
    )
    db.add(row)
    await db.flush()
    return row
