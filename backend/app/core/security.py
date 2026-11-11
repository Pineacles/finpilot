import hashlib
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from passlib.context import CryptContext

from app.core.config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

_JWT_ISSUER = "finpilot"
_JWT_AUDIENCE = "finpilot"


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def generate_api_key() -> str:
    return secrets.token_urlsafe(48)


API_KEY_HASH_PREFIX = "sha256:"


def api_key_digest(key: str) -> str:
    """sha256 hex of an agent API key: the value stored in `agent_keys.key_hash`.

    Keys are 288-bit random values, so a plain SHA-256 (no salt, no work
    factor) is enough and allows an indexed lookup."""
    return hashlib.sha256(key.encode()).hexdigest()


def hash_api_key(key: str) -> str:
    """Prefixed storage form of an agent API key (see `api_key_digest`)."""
    return API_KEY_HASH_PREFIX + api_key_digest(key)


def create_access_token(user_id: str) -> str:
    expire = datetime.now(UTC) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": user_id,
        "exp": expire,
        "type": "access",
        "iss": _JWT_ISSUER,
        "aud": _JWT_AUDIENCE,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def create_refresh_token(user_id: str) -> str:
    expire = datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    payload = {
        "sub": user_id,
        "exp": expire,
        "type": "refresh",
        "iss": _JWT_ISSUER,
        "aud": _JWT_AUDIENCE,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_token(token: str) -> dict:
    return jwt.decode(
        token,
        settings.SECRET_KEY,
        algorithms=[settings.ALGORITHM],
        issuer=_JWT_ISSUER,
        audience=_JWT_AUDIENCE,
    )
