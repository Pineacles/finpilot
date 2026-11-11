"""CSRF defence for cookie-authenticated requests: a strict Origin check.

The session cookie is SameSite=Strict; this is the second layer. For every unsafe
method, `Origin` must be one of APP_ORIGINS. When `Origin` is absent,
`Sec-Fetch-Site` must be `same-origin`. Otherwise the request is refused with 403.
Key-authenticated requests carry no cookie and never reach this check."""

from fastapi import HTTPException, Request

from app.core.config import settings

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _normalize(origin: str) -> str:
    return origin.strip().rstrip("/").lower()


def allowed_origins() -> frozenset[str]:
    return frozenset(_normalize(o) for o in settings.APP_ORIGINS.split(",") if o.strip())


def origin_allowed(request: Request) -> bool:
    origin = request.headers.get("origin")
    if origin is not None:
        return _normalize(origin) in allowed_origins()
    return request.headers.get("sec-fetch-site", "").lower() == "same-origin"


def check_origin(request: Request) -> None:
    """Raise 403 for an unsafe request that does not come from an allowed origin."""
    if request.method in SAFE_METHODS:
        return
    if not origin_allowed(request):
        raise HTTPException(status_code=403, detail="Cross-origin request refused")


async def enforce_origin(request: Request) -> None:
    """FastAPI dependency form of `check_origin`, for routes with no session yet (login)."""
    check_origin(request)
