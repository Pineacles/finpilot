"""TOTP (RFC 6238, SHA-1, 6 digits, 30 s) with replay protection and encrypted secrets."""

import hmac

import pyotp

from app.core import clock, crypto

STEP_SECONDS = 30
ISSUER = "FinPilot"


class TotpUnavailableError(RuntimeError):
    """Raised when a TOTP secret cannot be stored safely (no TOKEN_ENCRYPTION_KEY)."""


def new_secret() -> str:
    """160-bit base32 secret."""
    return pyotp.random_base32(length=32)


def provisioning_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=ISSUER)


def _usable_cipher_available() -> bool:
    """True only when TOKEN_ENCRYPTION_KEY holds at least one parseable Fernet key."""
    try:
        return crypto.encryption_enabled()
    except ValueError:  # a malformed key: Fernet() refuses it
        return False


def encrypt_secret(secret: str) -> str:
    """Encrypted form of a TOTP secret. Never returns plaintext: without a usable key it raises."""
    if not _usable_cipher_available():
        raise TotpUnavailableError("a valid TOKEN_ENCRYPTION_KEY is required to store a TOTP secret")
    stored = crypto.encrypt_value(secret)
    if not stored.startswith(crypto.PREFIX):
        raise TotpUnavailableError("TOTP secret was not encrypted")
    return stored


def decrypt_secret(stored: str) -> str:
    try:
        return crypto.decrypt_value(stored)
    except ValueError:
        return ""


def current_step(now: float | None = None) -> int:
    return int((clock.utcnow().timestamp() if now is None else now) // STEP_SECONDS)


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
