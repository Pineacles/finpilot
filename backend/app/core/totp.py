"""TOTP (RFC 6238, SHA-1, 6 digits, 30 s) with replay protection and encrypted secrets."""

import hmac
import time

import pyotp

from app.core import crypto
from app.core.config import settings

STEP_SECONDS = 30
ISSUER = "FinPilot"


class TotpUnavailableError(RuntimeError):
    """Raised when a TOTP secret cannot be stored safely (no TOKEN_ENCRYPTION_KEY)."""


def new_secret() -> str:
    """160-bit base32 secret."""
    return pyotp.random_base32(length=32)


def provisioning_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=ISSUER)


def encrypt_secret(secret: str) -> str:
    if not settings.TOKEN_ENCRYPTION_KEY.strip():
        raise TotpUnavailableError("TOKEN_ENCRYPTION_KEY is required to store a TOTP secret")
    return crypto.encrypt_value(secret)


def decrypt_secret(stored: str) -> str:
    return crypto.decrypt_value(stored)


def current_step(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // STEP_SECONDS)  # TODO(clock)


def matching_step(secret: str, code: str, last_step: int | None, now: float | None = None) -> int | None:
    """Step of `code` when it is valid for t-1..t+1 and newer than `last_step`, else None."""
    if not secret or not code.isascii() or not code.isdigit() or len(code) != 6:
        return None
    totp = pyotp.TOTP(secret)
    current = current_step(now)
    found: int | None = None
    for step in (current - 1, current, current + 1):
        expected = totp.at(step * STEP_SECONDS)
        if hmac.compare_digest(expected, code) and (last_step is None or step > last_step):
            found = step
    return found
