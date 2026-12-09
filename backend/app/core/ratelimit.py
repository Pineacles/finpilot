"""Rate limiting (slowapi, in-memory store: the API runs with one uvicorn worker).

Buckets are keyed by `get_client_ip`, which honours forwarded headers only behind a
trusted proxy (TRUST_PROXY_HEADERS). Ingest uses the key id as the bucket."""

from fastapi import HTTPException
from limits import parse
from slowapi import Limiter
from starlette.requests import Request

from app.core.client_ip import get_client_bucket

LOGIN_LIMIT = "10/minute"
INGEST_LIMIT = "60/minute"
# Per client address on the ingest route, counted BEFORE the key lookup: the route is reachable
# without a session (the tunnel lets it past the login gate), so guesses with made-up keys are
# throttled too. Above INGEST_LIMIT so one phone with a valid key never reaches it.
INGEST_IP_LIMIT = "120/minute"
PUBLIC_LIMIT = "60/minute"
# Data export: the CSV reads the filtered ledger, the archive reads everything the user owns.
EXPORT_LIMIT = "30/hour"
EXPORT_ARCHIVE_LIMIT = "6/hour"
# Subscriptions read the ledger of the signed-in user on every call; decisions are writes.
SUBSCRIPTIONS_LIMIT = "60/minute"
SUBSCRIPTIONS_WRITE_LIMIT = "30/minute"
# The projection reads the whole recent ledger of the signed-in user.
FORECAST_LIMIT = "30/minute"
# QR-bills: parsing is cheap, decoding an uploaded file starts a sandboxed child process.
# The weekly recap reads a week of the signed-in user's ledger.
RECAP_LIMIT = "30/minute"
# Adding an account by hand (the first-run guide and Settings).
ACCOUNT_CREATE_LIMIT = "20/minute"
QR_PARSE_LIMIT = "30/minute"
QR_SCAN_LIMIT = "10/minute"
QR_WRITE_LIMIT = "30/minute"


def key_bucket(request: Request) -> str:
    """Per agent key bucket (set by `require_ingest`), falling back to the client IP."""
    key_id = getattr(request.state, "agent_key_id", None)
    return f"key:{key_id}" if key_id else get_client_bucket(request)


limiter = Limiter(key_func=get_client_bucket)


_INGEST_IP_ITEM = parse(INGEST_IP_LIMIT)


async def ingest_ip_gate(request: Request) -> None:
    """429 when this client address made more than INGEST_IP_LIMIT ingest requests, valid key or not."""
    if limiter.enabled and not limiter.limiter.hit(_INGEST_IP_ITEM, "ingest-ip", get_client_bucket(request)):
        raise HTTPException(status_code=429, detail="Too many requests", headers={"Retry-After": "60"})
