"""Opaque server-side sessions (table `sessions`) and the session cookie."""

import datetime as dt
from dataclasses import dataclass

from fastapi import Request, Response
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.client_ip import get_client_ip
from app.core.config import settings
from app.core.tokens import new_session_token, sha256_hex
from app.models.enums import SessionState
from app.models.user import User, UserSession

LAST_SEEN_WRITE_INTERVAL = dt.timedelta(minutes=5)
MFA_PENDING_TTL = dt.timedelta(minutes=5)
COOKIE_NAME_SECURE = "__Host-fp_session"
COOKIE_NAME_DEV = "fp_session"


@dataclass(frozen=True, slots=True)
class SessionContext:
    user: User
    session: UserSession


def cookie_name() -> str:
    return COOKIE_NAME_SECURE if settings.COOKIE_SECURE else COOKIE_NAME_DEV


def set_session_cookie(response: Response, token: str, max_age: int) -> None:
    """HttpOnly, SameSite=Strict, Path=/, no Domain; Secure unless the development switch is on."""
    response.set_cookie(
        cookie_name(),
        token,
        max_age=max_age,
        path="/",
        secure=settings.COOKIE_SECURE,
        httponly=True,
        samesite="strict",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        cookie_name(), path="/", secure=settings.COOKIE_SECURE, httponly=True, samesite="strict"
    )


def request_cookie_token(request: Request) -> str | None:
    return request.cookies.get(cookie_name()) or None


async def create_session(
    db: AsyncSession,
    user: User,
    state: SessionState,
    request: Request,
    now: dt.datetime | None = None,
) -> tuple[str, UserSession]:
    """New session with a fresh random token. Returns (raw cookie token, row)."""
    now = now or clock.utcnow()
    if state == SessionState.MFA_PENDING:
        expires_at = now + MFA_PENDING_TTL
        idle_expires_at = expires_at
    else:
        expires_at = now + dt.timedelta(days=settings.SESSION_TTL_DAYS)
        idle_expires_at = now + dt.timedelta(days=settings.SESSION_IDLE_DAYS)
    token = new_session_token()
    row = UserSession(
        user_id=user.id,
        token_hash=sha256_hex(token),
        state=state.value,
        token_version=user.token_version,
        created_at=now,
        last_seen_at=now,
        idle_expires_at=idle_expires_at,
        expires_at=expires_at,
        user_agent=(request.headers.get("user-agent") or "")[:255] or None,
        ip=get_client_ip(request)[:45],
    )
    db.add(row)
    await db.flush()
    return token, row


async def rotate_token(db: AsyncSession, row: UserSession) -> str:
    """Give the session a fresh random token (the old one stops working at once) and return it.
    Used when the credentials change, so a token that leaked before the change is dead."""
    token = new_session_token()
    row.token_hash = sha256_hex(token)
    await db.flush()
    return token


def cookie_max_age(row: UserSession, now: dt.datetime) -> int:
    return max(1, int((row.expires_at - now).total_seconds()))


async def lookup_session(
    db: AsyncSession, token: str | None, states: tuple[SessionState, ...], now: dt.datetime | None = None
) -> SessionContext | None:
    """The session and its user when the token is valid for one of `states`, else None.

    Valid means: row exists, state matches, not past the absolute or idle expiry, and
    the session was created under the user's current `token_version`."""
    if not token:
        return None
    now = now or clock.utcnow()
    result = await db.execute(
        select(UserSession, User)
        .join(User, User.id == UserSession.user_id)
        .where(UserSession.token_hash == sha256_hex(token))
    )
    found = result.first()
    if found is None:
        return None
    session, user = found
    if SessionState(session.state) not in states:
        return None
    if now >= session.expires_at or now >= session.idle_expires_at:
        return None
    if session.token_version != user.token_version:
        return None
    if now - session.last_seen_at >= LAST_SEEN_WRITE_INTERVAL and session.state == SessionState.ACTIVE:
        session.last_seen_at = now
        session.idle_expires_at = now + dt.timedelta(days=settings.SESSION_IDLE_DAYS)
        await db.commit()  # throttled to once per interval, must survive a read-only request
    return SessionContext(user=user, session=session)


async def delete_session_by_token(db: AsyncSession, token: str | None) -> None:
    """Remove the session a cookie token points at (used to rotate on login)."""
    if token:
        await db.execute(delete(UserSession).where(UserSession.token_hash == sha256_hex(token)))


async def delete_session(db: AsyncSession, session: UserSession) -> None:
    await db.execute(delete(UserSession).where(UserSession.id == session.id))


async def delete_user_sessions(db: AsyncSession, user_id: str, except_id: str | None = None) -> None:
    stmt = delete(UserSession).where(UserSession.user_id == user_id)
    if except_id is not None:
        stmt = stmt.where(UserSession.id != except_id)
    await db.execute(stmt)


async def purge_expired(db: AsyncSession, now: dt.datetime | None = None) -> None:
    now = now or clock.utcnow()
    await db.execute(
        delete(UserSession).where((UserSession.expires_at <= now) | (UserSession.idle_expires_at <= now))
    )


async def list_sessions(db: AsyncSession, user_id: str, now: dt.datetime | None = None) -> list[UserSession]:
    now = now or clock.utcnow()
    result = await db.execute(
        select(UserSession)
        .where(
            UserSession.user_id == user_id,
            UserSession.state == SessionState.ACTIVE.value,
            UserSession.expires_at > now,
            UserSession.idle_expires_at > now,
        )
        .order_by(UserSession.created_at.desc())
    )
    return list(result.scalars())


async def revoke_user_session(db: AsyncSession, user_id: str, session_id: str) -> bool:
    result = await db.execute(
        delete(UserSession).where(UserSession.id == session_id, UserSession.user_id == user_id)
    )
    return bool(result.rowcount)
