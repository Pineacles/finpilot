"""TOTP enrollment: setup (secret generated, not active), enable (recovery codes), disable."""

import datetime as dt

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import totp
from app.core.tokens import new_recovery_code, recovery_code_digest
from app.models.enums import ActorKind
from app.models.user import RecoveryCode, User, UserSession
from app.services import audit
from app.services.auth import login
from app.services.auth.users import end_other_sessions

RECOVERY_CODE_COUNT = 10


class TotpSetupError(Exception):
    """A setup step is not allowed in the current state (maps to 409/400)."""


async def begin_setup(db: AsyncSession, user: User) -> tuple[str, str]:
    """Store a fresh encrypted secret (not enforced yet). Returns (secret, otpauth URI)."""
    if user.totp_enabled_at is not None:
        raise TotpSetupError("TOTP is already enabled")
    secret = totp.new_secret()
    user.totp_secret_enc = totp.encrypt_secret(secret)
    user.totp_last_step = None
    await db.flush()
    return secret, totp.provisioning_uri(secret, user.email)


async def new_recovery_codes(db: AsyncSession, user: User) -> list[str]:
    """Replace all recovery codes with ten new ones. Returns the plain codes (shown once)."""
    await db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    codes = [new_recovery_code() for _ in range(RECOVERY_CODE_COUNT)]
    db.add_all([RecoveryCode(user_id=user.id, code_hash=recovery_code_digest(c)) for c in codes])
    await db.flush()
    return codes


async def enable(
    db: AsyncSession, user: User, session: UserSession, code: str, now: dt.datetime, ip: str
) -> list[str] | None:
    """Activate TOTP when `code` matches the pending secret. None for a wrong code."""
    if user.totp_enabled_at is not None or not user.totp_secret_enc:
        raise TotpSetupError("start TOTP setup first")
    if not await login.verify_totp_checked(db, user.id, code, now, ip):
        return None
    user.totp_enabled_at = now
    codes = await new_recovery_codes(db, user)
    await end_other_sessions(db, user, session)
    await audit.record(db, action="auth.totp_enabled", actor_kind=ActorKind.USER, user_id=user.id)
    return codes


async def disable(db: AsyncSession, user: User, session: UserSession) -> None:
    user.totp_secret_enc = None
    user.totp_enabled_at = None
    user.totp_last_step = None
    await db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    await end_other_sessions(db, user, session)
    await audit.record(db, action="auth.totp_disabled", actor_kind=ActorKind.USER, user_id=user.id)
