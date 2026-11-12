"""Operator-side user lifecycle: create, delete, unlock, TOTP management and user listing.

Shared by the CLI (`python -m app.cli`) and any future admin UI. Nothing here commits:
the caller does. Every function writes an audit row with the given `actor_kind`.
"""

import datetime as dt
import re
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock, totp
from app.core.money import default_currency
from app.core.passwords import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH, hash_password_async
from app.models.agent_key import AgentKey
from app.models.audit import AuditLog
from app.models.enums import ActorKind
from app.models.user import LoginFailure, RecoveryCode, User
from app.services import audit, classifier, defaults
from app.services.actor import Actor
from app.services.auth import agent_keys, login, totp_setup
from app.services.auth.users import (
    clear_failures,
    end_all_sessions,
    get_user_by_email,
    normalize_email,
    set_password,
)

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_DISTINCT_CHARS = 5
DISPLAY_NAME_MAX = 100
CLI_CLIENT = "cli"  # stands in for a client address when the operator acts


class AdminError(ValueError):
    """An operator request that cannot be carried out; the message is safe to print."""


def check_password_strength(password: str, email: str) -> None:
    """Length 12..1024 (plan D.1), at least 5 distinct characters, and not the e-mail itself."""
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise AdminError(f"password must be {MIN_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters")
    if len(set(password)) < MIN_DISTINCT_CHARS:
        raise AdminError(f"password must use at least {MIN_DISTINCT_CHARS} different characters")
    if password.lower() in (email.lower(), email.lower().split("@")[0]):
        raise AdminError("password must not be the e-mail address")


async def require_user(db: AsyncSession, email: str) -> User:
    user = await get_user_by_email(db, email)
    if user is None:
        raise AdminError(f"no user with e-mail {normalize_email(email)}")
    return user


async def _record(db: AsyncSession, user: User, action: str, **fields: object) -> None:
    await audit.record(
        db,
        action=action,
        actor_kind=ActorKind.CLI,
        user_id=user.id,
        actor_email=user.email,
        entity_type="user",
        entity_id=user.id,
        **fields,  # type: ignore[arg-type]
    )


async def create_user(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    display_name: str,
    currency: str | None = None,
    timezone: str = "Europe/Zurich",
    with_defaults: bool = True,
) -> User:
    """Create a user (argon2 hash) and, unless `with_defaults` is off, its default categories
    and merchants. The default seeding commits, so the whole creation is durable on return."""
    email = normalize_email(email)
    if not EMAIL_PATTERN.match(email) or len(email) > 255:
        raise AdminError("invalid e-mail address")
    display_name = display_name.strip()
    if not 1 <= len(display_name) <= DISPLAY_NAME_MAX:
        raise AdminError(f"display name must be 1 to {DISPLAY_NAME_MAX} characters")
    currency = (currency or default_currency()).strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise AdminError("currency must be a three-letter code")
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise AdminError(f"unknown time zone {timezone!r}") from exc
    check_password_strength(password, email)
    if await get_user_by_email(db, email) is not None:
        raise AdminError(f"user {email} already exists")
    user = User(
        email=email,
        password_hash=await hash_password_async(password),
        display_name=display_name,
        base_currency=currency,
        timezone=timezone,
    )
    db.add(user)
    await db.flush()
    await _record(db, user, "user.create", after={"with_defaults": with_defaults, "currency": currency})
    if with_defaults:
        await defaults.seed_defaults(db, user.id)
    return user


async def delete_user(db: AsyncSession, user: User) -> str:
    """Delete the user; the database cascades remove everything they own. The user's audit rows
    keep their action and time but lose their before/after payloads (the column `user_id` is
    nulled by the cascade), and one tombstone row names the address and the delete event. The
    in-process classifier model for the user is evicted. Returns the deleted user's id."""
    user_id, email = user.id, user.email
    await db.execute(
        update(AuditLog)
        .where(or_(AuditLog.user_id == user_id, AuditLog.actor_email == email))
        .values(before=None, after=None)
    )
    classifier.evict_cached_model(user_id)
    await db.execute(delete(User).where(User.id == user_id))
    db.expunge(user)
    await audit.record(
        db,
        action="user.delete",
        actor_kind=ActorKind.CLI,
        user_id=None,
        actor_email=email,
        entity_type="user",
        entity_id=user_id,
    )
    return user_id


async def unlock_user(db: AsyncSession, user: User) -> bool:
    """Clear failed_login_count and locked_until. True when there was something to clear."""
    has_pairs = (
        await db.execute(select(LoginFailure.user_id).where(LoginFailure.user_id == user.id).limit(1))
    ).first() is not None
    was_locked = user.failed_login_count > 0 or user.locked_until is not None or has_pairs
    user.failed_login_count = 0
    user.failed_window_start = None
    user.locked_until = None
    await clear_failures(db, user.id)
    await db.flush()
    await _record(db, user, "user.unlock", after={"was_locked": was_locked})
    return was_locked


async def reset_password(
    db: AsyncSession,
    user: User,
    new_password: str,
    *,
    revoke_agent_keys: bool = False,
    now: dt.datetime | None = None,
) -> None:
    """New hash, `token_version += 1` (every session ends), lock cleared."""
    check_password_strength(new_password, user.email)
    await set_password(db, user, new_password)
    await _record(db, user, "user.password_reset")
    if revoke_agent_keys:
        revoked = await agent_keys.revoke_all_keys(
            db, Actor(kind=ActorKind.CLI, user_id=user.id), now or clock.utcnow()
        )
        await _record(db, user, "user.agent_keys_revoked", after={"revoked": revoked})


async def begin_totp(db: AsyncSession, user: User) -> tuple[str, str]:
    """Fresh pending secret and its otpauth URI (not enforced until `finish_totp`)."""
    try:
        secret, uri = await totp_setup.begin_setup(db, user)
        return secret, uri
    except (totp_setup.TotpSetupError, totp.TotpUnavailableError) as exc:
        raise AdminError(str(exc)) from exc


async def finish_totp(db: AsyncSession, user: User, code: str, now: dt.datetime) -> list[str]:
    """Activate TOTP when `code` matches the pending secret. Returns the recovery codes (shown once).
    All sessions end, as the second factor changes."""
    if user.totp_enabled_at is not None or not user.totp_secret_enc:
        raise AdminError("start TOTP setup first")
    if not await login.verify_totp_checked(db, user.id, code, now, CLI_CLIENT):
        raise AdminError("the code does not match")
    user.totp_enabled_at = now
    codes = await totp_setup.new_recovery_codes(db, user)
    await end_all_sessions(db, user)
    await _record(db, user, "user.totp_enable")
    return codes


async def disable_totp(db: AsyncSession, user: User) -> None:
    user.totp_secret_enc = None
    user.totp_enabled_at = None
    user.totp_last_step = None
    await db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    await end_all_sessions(db, user)
    await _record(db, user, "user.totp_disable")


async def new_recovery_codes(db: AsyncSession, user: User) -> list[str]:
    if user.totp_enabled_at is None:
        raise AdminError("TOTP is not enabled for this user")
    codes = await totp_setup.new_recovery_codes(db, user)
    await _record(db, user, "user.recovery_codes_new")
    return codes


@dataclass(frozen=True, slots=True)
class UserRow:
    email: str
    created_at: dt.datetime
    totp_enabled: bool
    locked_until: dt.datetime | None
    agent_keys: int


async def list_users(db: AsyncSession, now: dt.datetime) -> list[UserRow]:
    keys = (
        select(AgentKey.user_id, func.count().label("n"))
        .where(AgentKey.revoked_at.is_(None))
        .group_by(AgentKey.user_id)
        .subquery()
    )
    rows = await db.execute(
        select(User, func.coalesce(keys.c.n, 0))
        .outerjoin(keys, keys.c.user_id == User.id)
        .order_by(User.created_at, User.email)
    )
    return [
        UserRow(
            email=u.email,
            created_at=u.created_at,
            totp_enabled=u.totp_enabled_at is not None,
            locked_until=u.locked_until if login.is_locked(u, now) else None,
            agent_keys=int(n),
        )
        for u, n in rows.all()
    ]
