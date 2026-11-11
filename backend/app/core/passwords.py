"""Password hashing with argon2id (argon2-cffi defaults: t=3, m=64 MiB, p=4)."""

import anyio
import anyio.to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 1024

_hasher = PasswordHasher()

# Each argon2id run needs 64 MiB, so concurrent hashing is bounded: parallel logins
# queue instead of exhausting memory.
MAX_CONCURRENT_HASHES = 4
_limiter = anyio.CapacityLimiter(MAX_CONCURRENT_HASHES)

# A real argon2id hash of a random value nobody knows. Login verifies against it
# for unknown e-mails so both paths cost one argon2 verification.
DUMMY_HASH = _hasher.hash("dummy-password-for-constant-time-login-0f3a9c")


def password_length_ok(password: str) -> bool:
    return MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH


def hash_password(password: str) -> str:
    if not password_length_ok(password):
        raise ValueError(f"password must be {MIN_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters")
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """True when `password` matches. Oversized input is rejected before hashing."""
    if len(password) > MAX_PASSWORD_LENGTH:
        return False
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return False


async def hash_password_async(password: str) -> str:
    """`hash_password` in a worker thread so the event loop keeps serving requests."""
    return await anyio.to_thread.run_sync(hash_password, password, limiter=_limiter)


async def verify_password_async(password_hash: str, password: str) -> bool:
    """`verify_password` in a worker thread, with bounded concurrency."""
    return await anyio.to_thread.run_sync(verify_password, password_hash, password, limiter=_limiter)
