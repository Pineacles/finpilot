"""Password and TOTP verification with lockout per (account, client IP).

Every check first takes the user's row lock and re-reads the row (`populate_existing`),
so parallel attempts are serialised and each one sees the counters written by the one
before. The counters are incremented in SQL (atomic upserts).

Lockout policy:
- from 5 failures for one (account, client IP) pair that pair refuses logins for 15
  minutes (it never grows longer). Failures from one IP never lock another IP out, so a
  stranger who knows the e-mail address cannot keep the owner out. Counters are forgotten
  once the last failure is older than 24 hours. The IP is stored as a keyed hash only.
- an account-wide lock (15 minutes) engages only when failures across all IPs reach
  `LOGIN_ACCOUNT_CEILING` (default 50) within an hour, so a distributed guesser is throttled.
- wrong password, locked pair and locked account all answer the same 401.
Existing sessions are unaffected by a lock. An operator can clear everything at once with
`python -m app.cli unlock-user --email E`.

Nothing here commits: the endpoint commits after every outcome, failures included,
so counters, locks and audit rows survive the 401 response."""

import datetime as dt
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import case, delete, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import totp
from app.core.client_ip import normalize_client
from app.core.config import settings
from app.core.passwords import DUMMY_HASH, hash_password_async, needs_rehash, verify_password_async
from app.core.tokens import keyed_ip_digest, recovery_code_digest
from app.models.enums import ActorKind
from app.models.user import LoginFailure, RecoveryCode, User
from app.services import audit
from app.services.auth.users import get_user_by_email, normalize_email

LOCK_THRESHOLD = 5
LOCK_BASE = dt.timedelta(minutes=15)
LOCK_MAX = dt.timedelta(minutes=15)  # owner decision: a lock never keeps the owner out for long
FAILURE_MEMORY = dt.timedelta(hours=24)
ACCOUNT_WINDOW = dt.timedelta(hours=1)
ACCOUNT_LOCK = dt.timedelta(minutes=15)
MAX_PAIR_ROWS_PER_USER = 500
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


def ip_digest(ip: str) -> str:
    key = settings.TOKEN_ENCRYPTION_KEY.split(",")[0].strip() or "finpilot-no-key"
    return keyed_ip_digest(normalize_client(ip), key)


def is_locked(user: User, now: dt.datetime) -> bool:
    """Account-wide lock (the ceiling across all IPs)."""
    return user.locked_until is not None and user.locked_until > now


async def _pair_locked(db: AsyncSession, user_id: str, ip_hash: str, now: dt.datetime) -> bool:
    locked_until = (
        await db.execute(
            select(LoginFailure.locked_until).where(
                LoginFailure.user_id == user_id, LoginFailure.ip_hash == ip_hash
            )
        )
    ).scalar_one_or_none()
    return locked_until is not None and locked_until > now


async def locked_for(db: AsyncSession, user: User, ip: str, now: dt.datetime) -> bool:
    """True when this attempt is refused: account-wide lock, or this (account, IP) pair is locked."""
    return is_locked(user, now) or await _pair_locked(db, user.id, ip_digest(ip), now)


async def lock_user(db: AsyncSession, user_id: str) -> User | None:
    """The user row under a row lock with fresh column values."""
    return (
        await db.execute(
            select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def prune_failures(db: AsyncSession, now: dt.datetime, user_id: str | None = None) -> None:
    """Drop counters older than the memory window, and for one user keep a bounded row count
    (the newest unlocked rows; currently locked rows are never evicted)."""
    stale = delete(LoginFailure).where(LoginFailure.last_failed_at < now - FAILURE_MEMORY)
    if user_id is not None:
        stale = stale.where(LoginFailure.user_id == user_id)
    await db.execute(stale)
    if user_id is None:
        return
    excess = (
        select(LoginFailure.user_id, LoginFailure.ip_hash)
        .where(
            LoginFailure.user_id == user_id,
            (LoginFailure.locked_until.is_(None)) | (LoginFailure.locked_until <= now),
        )
        .order_by(LoginFailure.last_failed_at.desc())
        .offset(MAX_PAIR_ROWS_PER_USER)
    )
    await db.execute(
        delete(LoginFailure).where(tuple_(LoginFailure.user_id, LoginFailure.ip_hash).in_(excess))
    )


async def _count_pair_failure(db: AsyncSession, user_id: str, ip_hash: str, now: dt.datetime) -> int:
    """Atomic upsert of the pair counter (1 again when the last failure is past the memory window)."""
    insert = pg_insert(LoginFailure).values(
        user_id=user_id, ip_hash=ip_hash, failed_count=1, last_failed_at=now
    )
    stmt = insert.on_conflict_do_update(
        index_elements=[LoginFailure.user_id, LoginFailure.ip_hash],
        set_={
            "failed_count": case(
                (LoginFailure.last_failed_at < now - FAILURE_MEMORY, 1),
                else_=LoginFailure.failed_count + 1,
            ),
            "last_failed_at": now,
        },
    ).returning(LoginFailure.failed_count)
    count: int = (await db.execute(stmt)).scalar_one()
    return count


async def _count_account_failure(db: AsyncSession, user: User, now: dt.datetime) -> int:
    """Atomic count of failures from all IPs in a one hour window."""
    fresh = (User.failed_window_start.is_not(None)) & (User.failed_window_start >= now - ACCOUNT_WINDOW)
    row = (
        await db.execute(
            update(User)
            .where(User.id == user.id)
            .values(
                failed_login_count=case((fresh, User.failed_login_count + 1), else_=1),
                failed_window_start=case((fresh, User.failed_window_start), else_=now),
            )
            .returning(User.failed_login_count, User.failed_window_start)
            .execution_options(synchronize_session=False)
        )
    ).one()
    user.failed_login_count, user.failed_window_start = row
    return int(row[0])


async def _record_failure(db: AsyncSession, user: User, ip: str, now: dt.datetime, action: str) -> None:
    """Count one failure for the pair and the account and engage the locks from the returned counts."""
    ip_hash = ip_digest(ip)
    pair_count = await _count_pair_failure(db, user.id, ip_hash, now)
    account_count = await _count_account_failure(db, user, now)
    await audit.record(db, action=action, actor_kind=ActorKind.USER, user_id=user.id)
    duration = lock_duration(pair_count)
    if duration is not None:
        locked_until = now + duration
        await db.execute(
            update(LoginFailure)
            .where(LoginFailure.user_id == user.id, LoginFailure.ip_hash == ip_hash)
            .values(locked_until=locked_until)
        )
        await audit.record(
            db,
            action="auth.lockout",
            actor_kind=ActorKind.SYSTEM,
            user_id=user.id,
            after={
                "scope": "client",
                "failed_login_count": pair_count,
                "locked_until": locked_until.isoformat(),
            },
        )
    if account_count >= settings.LOGIN_ACCOUNT_CEILING:
        user.locked_until = now + ACCOUNT_LOCK
        await audit.record(
            db,
            action="auth.lockout",
            actor_kind=ActorKind.SYSTEM,
            user_id=user.id,
            after={
                "scope": "account",
                "failed_login_count": account_count,
                "locked_until": user.locked_until.isoformat(),
            },
        )
    await prune_failures(db, now, user.id)
    await db.flush()


async def _record_locked_attempt(db: AsyncSession, user: User) -> None:
    await audit.record(db, action="auth.login_locked", actor_kind=ActorKind.USER, user_id=user.id)


async def _record_success(db: AsyncSession, user: User, ip: str, now: dt.datetime) -> None:
    """A success forgets this client's own failures (never another client's)."""
    await db.execute(
        delete(LoginFailure).where(LoginFailure.user_id == user.id, LoginFailure.ip_hash == ip_digest(ip))
    )
    user.last_login_at = now


async def check_password(
    db: AsyncSession, email: str, password: str, now: dt.datetime, ip: str
) -> PasswordResult:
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

    password_ok = await verify_password_async(user.password_hash, password)
    if await locked_for(db, user, ip, now):
        await _record_locked_attempt(db, user)
        return PasswordResult(PasswordOutcome.INVALID)
    if not password_ok:
        await _record_failure(db, user, ip, now, "auth.login_failed")
        return PasswordResult(PasswordOutcome.INVALID)

    if needs_rehash(user.password_hash):
        user.password_hash = await hash_password_async(password)
    if user.totp_enabled_at is not None:
        return PasswordResult(PasswordOutcome.TOTP_REQUIRED, user)
    await _record_success(db, user, ip, now)
    await audit.record(db, action="auth.login", actor_kind=ActorKind.USER, user_id=user.id)
    return PasswordResult(PasswordOutcome.OK, user)


async def check_reauth_password(
    db: AsyncSession, user_id: str, password: str, now: dt.datetime, ip: str
) -> bool:
    """Password re-entry by a signed-in user (TOTP setup and disable): the same locked,
    atomic path as login. Failures count toward the lockout."""
    user = await lock_user(db, user_id)
    if user is None:
        return False
    ok = await verify_password_async(user.password_hash, password)
    if await locked_for(db, user, ip, now):
        await _record_locked_attempt(db, user)
        return False
    if not ok:
        await _record_failure(db, user, ip, now, "auth.reauth_failed")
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


async def verify_totp_checked(db: AsyncSession, user_id: str, code: str, now: dt.datetime, ip: str) -> bool:
    """Verify a TOTP code anywhere (enable, disable): locked and counted like a login step.
    A wrong code is an `auth.totp_failed` failure; while locked every code is refused."""
    user = await lock_user(db, user_id)
    if user is None:
        return False
    if await locked_for(db, user, ip, now):
        await _record_locked_attempt(db, user)
        return False
    if not await _totp_code_valid(db, user, code):
        await _record_failure(db, user, ip, now, "auth.totp_failed")
        return False
    return True


async def check_reauth(
    db: AsyncSession,
    user: User,
    password: str,
    code: str | None,
    now: dt.datetime,
    ip: str,
    *,
    require_totp: bool = False,
) -> bool:
    """Re-authentication for a sensitive action by a signed-in user: the password, and a TOTP code
    when the account has TOTP (or `require_totp`, where the action only exists with TOTP). Both
    steps run on the same locked, counted path as login, so every failure counts toward the lockout
    and a locked account refuses even correct answers. The caller commits after any outcome."""
    if not await check_reauth_password(db, user.id, password, now, ip):
        return False
    if user.totp_enabled_at is None and not require_totp:
        return True
    return code is not None and await verify_totp_checked(db, user.id, code, now, ip)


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
    ip: str,
) -> User | None:
    """Second step of a login. Returns the user on success, None on any failure
    (failures and locks are recorded, same as for passwords)."""
    user = await lock_user(db, user_id)
    if user is None or user.totp_enabled_at is None:
        return None
    if await locked_for(db, user, ip, now):
        await _record_locked_attempt(db, user)
        return None
    if code is not None:
        ok = await _totp_code_valid(db, user, code)
    elif recovery_code is not None:
        ok = await _recovery_code_valid(db, user, recovery_code, now)
    else:
        ok = False
    if not ok:
        await _record_failure(db, user, ip, now, "auth.totp_failed")
        return None
    await _record_success(db, user, ip, now)
    await audit.record(db, action="auth.login", actor_kind=ActorKind.USER, user_id=user.id)
    return user
