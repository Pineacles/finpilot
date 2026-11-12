"""Rate limiting (slowapi, in-memory store: the API runs with one uvicorn worker).

Buckets are keyed by `get_client_ip`, which honours forwarded headers only behind a
trusted proxy (TRUST_PROXY_HEADERS). Ingest uses the key id as the bucket."""

from slowapi import Limiter
from starlette.requests import Request

from app.core.client_ip import get_client_bucket

LOGIN_LIMIT = "10/minute"
INGEST_LIMIT = "60/minute"
PUBLIC_LIMIT = "60/minute"


def key_bucket(request: Request) -> str:
    """Per agent key bucket (set by `require_ingest`), falling back to the client IP."""
    key_id = getattr(request.state, "agent_key_id", None)
    return f"key:{key_id}" if key_id else get_client_bucket(request)


limiter = Limiter(key_func=get_client_bucket)
