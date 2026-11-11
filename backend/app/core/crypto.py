"""Encryption at rest for a few sensitive user settings (Fernet).

Values are stored as ``enc:v1:<fernet token>``. Reads accept legacy plaintext
(no prefix) so existing rows keep working until the migration encrypts them.
There is no plaintext mode: without a usable TOKEN_ENCRYPTION_KEY, storing a
secret raises EncryptionNotConfigured (production refuses to start without one,
see core/config.py). Losing the key makes encrypted values unreadable: they read
back as empty and must be re-entered.
"""

import logging
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import settings

logger = logging.getLogger(__name__)

PREFIX = "enc:v1:"


class EncryptionNotConfigured(RuntimeError):
    """A secret was to be stored but TOKEN_ENCRYPTION_KEY is not set."""

    def __init__(self) -> None:
        super().__init__("TOKEN_ENCRYPTION_KEY is not set: secrets cannot be stored")


@lru_cache(maxsize=4)
def _fernet_for(keys: str) -> MultiFernet | None:
    parts = [k.strip() for k in keys.split(",") if k.strip()]
    if not parts:
        return None
    return MultiFernet([Fernet(k.encode()) for k in parts])


def _fernet() -> MultiFernet | None:
    return _fernet_for(settings.TOKEN_ENCRYPTION_KEY)


def encryption_enabled() -> bool:
    return _fernet() is not None


def encrypt_value(value: str) -> str:
    if not value or value.startswith(PREFIX):
        return value
    f = _fernet()
    if f is None:
        raise EncryptionNotConfigured
    return PREFIX + f.encrypt(value.encode()).decode()


def decrypt_value(value: str) -> str:
    if not value or not value.startswith(PREFIX):
        return value
    f = _fernet()
    if f is None:
        logger.error("Encrypted setting found but TOKEN_ENCRYPTION_KEY is not set")
        return ""
    try:
        return f.decrypt(value[len(PREFIX) :].encode()).decode()
    except InvalidToken:
        logger.error("Could not decrypt a stored setting (wrong TOKEN_ENCRYPTION_KEY?)")
        return ""


def encrypt_bytes(data: bytes) -> bytes | None:
    """Fernet token for raw bytes, or None when no key is configured (callers then store nothing)."""
    f = _fernet()
    return f.encrypt(data) if f is not None else None


def decrypt_bytes(token: bytes) -> bytes | None:
    """The plain bytes for a token from `encrypt_bytes`, or None when it cannot be decrypted."""
    f = _fernet()
    if f is None:
        return None
    try:
        return f.decrypt(token)
    except InvalidToken:
        logger.error("Could not decrypt a stored file (wrong TOKEN_ENCRYPTION_KEY?)")
        return None
