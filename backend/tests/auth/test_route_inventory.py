"""Every route is authenticated unless it is on this reviewed allowlist."""

from fastapi.routing import APIRoute

from app.api.deps import auth as deps
from app.main import app

AUTH_DEPENDENCIES = {
    deps.current_session,
    deps.pending_session,
    deps.current_user,
    deps.get_user_by_api_key,
    deps.get_user_by_api_key_read,
    deps.current_actor,
}

# Reachable without a session or key, and why.
PUBLIC = {
    ("POST", "/api/auth/login"): "starts a session; rate limited, origin checked, constant-time",
    ("GET", "/health"): "liveness probe, no data",
    ("GET", "/api/public/portfolio/{token}"): "owner-enabled public share, 256-bit token",
    ("GET", "/api/public/portfolio/{token}/chart/{ticker}"): "public share",
    ("GET", "/api/public/portfolio/{token}/trades"): "public share",
    ("GET", "/api/public/portfolio/{token}/live-prices"): "public share",
    ("GET", "/api/public/portfolio/{token}/value-timeline"): "public share",
    ("GET", "/api/public/portfolio/{token}/history"): "public share",
    ("GET", "/api/docs/agent"): "route documentation generated from the route table, no user data",
    ("GET", "/api/docs/agent/json"): "same",
    ("GET", "/api/docs/agent/summary"): "same",
}
FRAMEWORK_ROUTES = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}


def _dependency_calls(dependant) -> set:
    found = {dependant.call}
    for sub in dependant.dependencies:
        found |= _dependency_calls(sub)
    return found


def _is_authenticated(dependant) -> bool:
    calls = _dependency_calls(dependant)
    if calls & AUTH_DEPENDENCIES:
        return True
    return any(getattr(c, "__qualname__", "").startswith(("require_key", "require_ingest")) for c in calls)


def _effective_routes():
    """(method, path, dependant) for every route, with prefixes of included routers applied."""
    for route in app.routes:
        if hasattr(route, "effective_route_contexts"):
            for ctx in route.effective_route_contexts():
                yield ctx.methods, ctx.path, ctx.dependant
        elif isinstance(route, APIRoute):
            yield route.methods, route.path, route.dependant
        else:
            assert route.path in FRAMEWORK_ROUTES, route.path


def test_only_reviewed_routes_are_public():
    seen = 0
    open_routes = set()
    for methods, path, dependant in _effective_routes():
        seen += 1
        if not _is_authenticated(dependant):
            open_routes |= {(m, path) for m in methods - {"HEAD"}}
    assert seen > 100
    assert open_routes == set(PUBLIC), open_routes ^ set(PUBLIC)
