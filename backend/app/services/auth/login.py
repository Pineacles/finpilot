"""Password and TOTP verification with per-account lockout.

Every check first takes the user's row lock and re-reads the row (`populate_existing`),
so parallel attempts are serialised and each one sees the failure counter and lock
written by the one before. The counter itself is incremented in SQL.

Lockout policy: from 5 failures the account refuses new logins for 15 minutes (it
never grows longer, so the owner is not kept out), and the counter is forgotten once
the last failure is older than 24 hours. Existing sessions are unaffected by a lock.
An operator can clear a lock at once with `python -m app.cli unlock-user --email E`.

Nothing here commits: the endpoint commits after every outcome, failures included,
so counters, locks and audit rows survive the 401 response."""

import datetime as dt
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import totp
from app.core.passwords import DUMMY_HASH, hash_password_async, needs_rehash, verify_password_async
from app.core.tokens import recovery_code_digest
from app.models.audit import AuditLog
from app.models.enums import ActorKind
from app.models.user import RecoveryCode, User
from app.services import audit
from app.services.auth.users import get_user_by_email, normalize_email

LOCK_THRESHOLD = 5
LOCK_BASE = dt.timedelta(minutes=15)
LOCK_MAX = dt.timedelta(minutes=15)  # owner decision: a lock never keeps the owner out for long
FAILURE_MEMORY = dt.timedelta(hours=24)
FAILURE_ACTIONS = ("auth.login_failed", "auth.totp_failed", "auth.reauth_failed")
_MAX_DOUBLINGS = 10


class PasswordOutcome(StrEnum):
    OK = "ok"
    TOTP_REQUIRED = "totp_required"
    INVALID = "invalid"


@dataclass(frozen=True, slots=True)
class PasswordResult:
    outcome: PasswordOutcome
    user: User | None = None


def lock_duration(failed_count: int) -> dt.timedelta | None:
    """None below the threshold, else min(15 min * 2^(count - 5), LOCK_MAX)."""
    if failed_count < LOCK_THRESHOLD:
        return None
    doublings = min(failed_count - LOCK_THRESHOLD, _MAX_DOUBLINGS)
    return min(LOCK_BASE * (1 << doublings), LOCK_MAX)


def is_locked(user: User, now: dt.datetime) -> bool:
    return user.locked_until is not None and user.locked_until > now


async def lock_user(db: AsyncSession, user_id: str, now: dt.datetime) -> User | None:
    """The user row under a row lock with fresh column values, stale failures forgotten."""
    user = (
        await db.execute(
            select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if user is not None:
        await forget_stale_failures(db, user, now)
    return user


async def forget_stale_failures(db: AsyncSession, user: User, now: dt.datetime) -> None:
    """Reset the counter when the last failure is older than 24 hours."""
    if user.failed_login_count == 0 or is_locked(user, now):
        return
    last = (
        await db.execute(
            select(func.max(AuditLog.created_at)).where(
                AuditLog.user_id == user.id, AuditLog.action.in_(FAILURE_ACTIONS)
            )
        )
    ).scalar_one_or_none()
    if last is None or now - last > FAILURE_MEMORY:
        user.failed_login_count = 0
        user.locked_until = None
        await db.flush()


async def _record_failure(db: AsyncSession, user: User, now: dt.datetime, action: str) -> None:
    """Count one failure atomically in SQL and engage the lock from the returned count."""
    count = (
        await db.execute(
            update(User)
            .where(User.id == user.id)
            .values(failed_login_count=User.failed_login_count + 1)
            .returning(User.failed_login_count)
            .execution_options(synchronize_session=False)
        )
    ).scalar_one()
    user.failed_login_count = count
    await audit.record(db, action=action, actor_kind=ActorKind.USER, user_id=user.id)
    duration = lock_duration(count)
    if duration is not None:
        user.locked_until = now + duration
        await audit.record(
            db,
            action="auth.lockout",
            actor_kind=ActorKind.SYSTEM,
            user_id=user.id,
            after={"failed_login_count": count, "locked_until": user.locked_until.isoformat()},
        )
    await db.flush()


async def _record_locked_attempt(db: AsyncSession, user: User) -> None:
    await audit.record(db, action="auth.login_locked", actor_kind=ActorKind.USER, user_id=user.id)


def _record_success(user: User, now: dt.datetime) -> None:
    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now


async def check_password(db: AsyncSession, email: str, password: str, now: dt.datetime) -> PasswordResult:
    """Verify e-mail and password. Exactly one argon2 verification runs on every path
    (a fixed dummy hash for unknown e-mails), and a lock is only applied after it, so
    unknown, wrong and locked accounts cost the same and answer the same."""
    found = await get_user_by_email(db, email, for_update=True)
    if found is None:
        await verify_password_async(DUMMY_HASH, password)
        await audit.record(
            db, action="auth.login_failed", actor_kind=ActorKind.USER, actor_email=normalize_email(email)
        )
        return PasswordResult(PasswordOutcome.INVALID)
    user = found
    await forget_stale_failures(db, user, now)

    password_ok = await verify_password_async(user.password_hash, password)
    if is_locked(user, now):
        await _record_locked_attempt(db, user)
        return PasswordResult(PasswordOutcome.INVALID)
    if not password_ok:
        await _record_failure(db, user, now, "auth.login_failed")
        return PasswordResult(PasswordOutcome.INVALID)

    if needs_rehash(user.password_hash):
        user.password_hash = await hash_password_async(password)
    if user.totp_enabled_at is not None:
        return PasswordResult(PasswordOutcome.TOTP_REQUIRED, user)
    _record_success(user, now)
    await audit.record(db, action="auth.login", actor_kind=ActorKind.USER, user_id=user.id)
    return PasswordResult(PasswordOutcome.OK, user)


async def check_reauth_password(db: AsyncSession, user_id: str, password: str, now: dt.datetime) -> bool:
    """Password re-entry by a signed-in user (TOTP setup and disable): the same locked,
    atomic path as login. Failures count toward the lockout."""
    user = await lock_user(db, user_id, now)
    if user is None:
        return False
    ok = await verify_password_async(user.password_hash, password)
    if is_locked(user, now):
        await _record_locked_attempt(db, user)
        return False
    if not ok:
        await _record_failure(db, user, now, "auth.reauth_failed")
        return False
    return True


async def _consume_totp_step(db: AsyncSession, user: User, step: int) -> bool:
    """Atomically advance `totp_last_step`; False when a concurrent request already used it."""
    result = await db.execute(
        update(User)
        .where(User.id == user.id, (User.totp_last_step.is_(None)) | (User.totp_last_step < step))
        .values(totp_last_step=step)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        return False
    user.totp_last_step = step
    return True


async def _totp_code_valid(db: AsyncSession, user: User, code: str) -> bool:
    """True once for each valid, not yet used code (replay-protected)."""
    if not user.totp_secret_enc:
        return False
    step = totp.matching_step(totp.decrypt_secret(user.totp_secret_enc), code, user.totp_last_step)
    if step is None:
        return False
    return await _consume_totp_step(db, user, step)


async def verify_totp_checked(db: AsyncSession, user_id: str, code: str, now: dt.datetime) -> bool:
    """Verify a TOTP code anywhere (enable, disable): locked and counted like a login step.
    A wrong code is an `auth.totp_failed` failure; while locked every code is refused."""
    user = await lock_user(db, user_id, now)
    if user is None:
        return False
    if is_locked(user, now):
        await _record_locked_attempt(db, user)
        return False
    if not await _totp_code_valid(db, user, code):
        await _record_failure(db, user, now, "auth.totp_failed")
        return False
    return True


async def _recovery_code_valid(db: AsyncSession, user: User, code: str, now: dt.datetime) -> bool:
    """Single use: the row is claimed with a conditional update."""
    digest = recovery_code_digest(code)
    row_id = (
        await db.execute(
            select(RecoveryCode.id).where(
                RecoveryCode.user_id == user.id,
                RecoveryCode.code_hash == digest,
                RecoveryCode.used_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if row_id is None:
        return False
    claimed = await db.execute(
        update(RecoveryCode)
        .where(RecoveryCode.id == row_id, RecoveryCode.used_at.is_(None))
        .values(used_at=now)
    )
    if claimed.rowcount != 1:
        return False
    await audit.record(db, action="auth.recovery_code_used", actor_kind=ActorKind.USER, user_id=user.id)
    return True


async def check_second_factor(
    db: AsyncSession,
    user_id: str,
    *,
    code: str | None,
    recovery_code: str | None,
    now: dt.datetime,
) -> User | None:
    """Second step of a login. Returns the user on success, None on any failure
    (failures and locks are recorded, same as for passwords)."""
    user = await lock_user(db, user_id, now)
    if user is None or user.totp_enabled_at is None:
        return None
    if is_locked(user, now):
        await _record_locked_attempt(db, user)
        return None
    if code is not None:
        ok = await _totp_code_valid(db, user, code)
    elif recovery_code is not None:
        ok = await _recovery_code_valid(db, user, recovery_code, now)
    else:
        ok = False
    if not ok:
        await _record_failure(db, user, now, "auth.totp_failed")
        return None
    _record_success(user, now)
    await audit.record(db, action="auth.login", actor_kind=ActorKind.USER, user_id=user.id)
    return user
