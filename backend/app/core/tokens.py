"""Random tokens and their stored digests: session tokens, agent keys, recovery codes."""

import hashlib
import hmac
import secrets
import uuid

from app.models.enums import AgentScope

_SCOPE_LETTER = {AgentScope.READ: "r", AgentScope.WRITE: "w", AgentScope.INGEST: "i"}
_LETTER_SCOPE = {v: k for k, v in _SCOPE_LETTER.items()}
KEY_PREFIX_LENGTH = 12
_RECOVERY_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def sha256_hex(value: str) -> str:
    """Digest stored in the database. The inputs are 80 to 256 bit random values,
    so a plain SHA-256 is enough and allows an indexed lookup."""
    return hashlib.sha256(value.encode()).hexdigest()


def keyed_ip_digest(ip: str, key: str) -> str:
    """HMAC-SHA256 of a client address, so the database never holds a raw IP but equal
    addresses still map to the same row. `key` is a server secret (rotating it only
    forgets the counters)."""
    return hmac.new(key.encode(), b"finpilot-login-ip\0" + ip.encode(), hashlib.sha256).hexdigest()


def new_session_token() -> str:
    """256-bit random cookie value (43 base64url characters)."""
    return secrets.token_urlsafe(32)


def new_agent_key(scope: AgentScope) -> str:
    """`fp_<scope letter>_<43 chars>`, shown once at creation."""
    return f"fp_{_SCOPE_LETTER[scope]}_{secrets.token_urlsafe(32)}"


def agent_key_prefix(key: str) -> str:
    """Non-secret leading part of a key, for display and logs."""
    return key[:KEY_PREFIX_LENGTH]


def scope_from_key_format(key: str) -> AgentScope | None:
    """Scope letter of a well-formed key, None for anything else (cheap pre-check)."""
    if len(key) != 5 + 43 or not key.startswith("fp_") or key[4] != "_":
        return None
    return _LETTER_SCOPE.get(key[3])


def new_recovery_code() -> str:
    """80 random bits as `XXXX-XXXX-XXXX-XXXX` (16 base32 characters)."""
    raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(16))
    return "-".join(raw[i : i + 4] for i in range(0, 16, 4))


def normalize_recovery_code(code: str) -> str:
    """Canonical form for hashing: upper case, no dashes or spaces."""
    return "".join(ch for ch in code.upper() if ch not in "- ")


def recovery_code_digest(code: str) -> str:
    return sha256_hex(normalize_recovery_code(code))


def is_uuid(value: str) -> bool:
    """Guard for path ids before they reach a uuid column."""
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True
