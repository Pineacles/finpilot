"""User lookups and credential-change helpers shared by the API and the CLI."""

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.passwords import hash_password_async
from app.models.user import LoginFailure, User, UserSession
from app.services.auth import sessions


def normalize_email(email: str) -> str:
    return email.strip().lower()


async def get_user_by_email(db: AsyncSession, email: str, *, for_update: bool = False) -> User | None:
    stmt = select(User).where(User.email == normalize_email(email))
    if for_update:
        # populate_existing: the row lock must yield the current counters, not a stale loaded copy
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one_or_none()


async def clear_failures(db: AsyncSession, user_id: str) -> None:
    """Forget every per-IP login failure counter of one account (unlock, password reset)."""
    await db.execute(delete(LoginFailure).where(LoginFailure.user_id == user_id))


async def end_all_sessions(db: AsyncSession, user: User) -> None:
    """`token_version += 1` makes every session of the user invalid at once; rows are removed too."""
    user.token_version += 1
    await sessions.delete_user_sessions(db, user.id)
    await db.flush()


async def end_other_sessions(db: AsyncSession, user: User, keep: UserSession) -> None:
    """Bump `token_version` (all other sessions end) and keep the calling session signed in."""
    user.token_version += 1
    await sessions.delete_user_sessions(db, user.id, except_id=keep.id)
    keep.token_version = user.token_version
    await db.flush()


async def set_password(db: AsyncSession, user: User, new_password: str) -> None:
    """New hash, all sessions ended, lock cleared (reset-password)."""
    user.password_hash = await hash_password_async(new_password)
    user.failed_login_count = 0
    user.failed_window_start = None
    user.locked_until = None
    await clear_failures(db, user.id)
    await end_all_sessions(db, user)


async def set_new_password(db: AsyncSession, user: User, keep: UserSession, new_password: str) -> str:
    """New hash for a signed-in user's own change: every other session ends, `keep` stays signed in
    under a NEW token (returned: the caller sets it as the cookie). The old token is dead."""
    user.password_hash = await hash_password_async(new_password)
    await end_other_sessions(db, user, keep)
    return await sessions.rotate_token(db, keep)
