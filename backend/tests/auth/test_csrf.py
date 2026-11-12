import pytest

from app.core import csrf
from app.core.config import settings

PATH = "/api/agent-keys"
BODY = {"name": "n", "scope": "read", "password": "test-password-1"}  # the `user` fixture default


async def test_post_without_origin_403(auth_client):
    auth_client.headers.pop("Origin")
    resp = await auth_client.post(PATH, json=BODY)
    assert resp.status_code == 403


async def test_post_foreign_origin_403(auth_client):
    resp = await auth_client.post(PATH, json=BODY, headers={"Origin": "https://evil.example"})
    assert resp.status_code == 403


async def test_post_same_origin_ok(auth_client):
    assert (await auth_client.post(PATH, json=BODY)).status_code == 201


async def test_sec_fetch_site_same_origin_is_accepted_without_origin(auth_client):
    auth_client.headers.pop("Origin")
    ok = await auth_client.post(PATH, json=BODY, headers={"Sec-Fetch-Site": "same-origin"})
    assert ok.status_code == 201
    for value in ("cross-site", "same-site", "none", ""):
        bad = await auth_client.post(PATH, json=BODY, headers={"Sec-Fetch-Site": value})
        assert bad.status_code == 403, value


async def test_foreign_origin_wins_over_same_origin_fetch_metadata(auth_client):
    resp = await auth_client.post(
        PATH, json=BODY, headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "same-origin"}
    )
    assert resp.status_code == 403


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
async def test_every_unsafe_method_is_checked(auth_client, method):
    resp = await auth_client.request(
        method,
        "/api/agent-keys/00000000-0000-4000-8000-000000000001",
        headers={"Origin": "https://evil.example"},
    )
    assert resp.status_code in (403, 405)
    if method == "DELETE":
        assert resp.status_code == 403


async def test_get_needs_no_origin(auth_client):
    auth_client.headers.pop("Origin")
    assert (await auth_client.get(PATH)).status_code == 200


async def test_unauthenticated_post_is_401_not_403(client):
    assert (await client.post(PATH, json=BODY)).status_code == 401


async def test_api_key_request_skips_origin_check(agent_client):
    c = await agent_client("write")
    assert "Origin" not in c.headers
    resp = await c.post("/api/agent/rules", json={})
    assert resp.status_code == 422  # passed auth and CSRF, failed body validation


async def test_empty_app_origins_fails_closed(auth_client, monkeypatch):
    monkeypatch.setattr(settings, "APP_ORIGINS", "")
    assert (await auth_client.post(PATH, json=BODY)).status_code == 403


async def test_multiple_origins_and_normalisation(auth_client, monkeypatch):
    monkeypatch.setattr(settings, "APP_ORIGINS", "https://a.example, https://App.Example/")
    ok = await auth_client.post(PATH, json=BODY, headers={"Origin": "https://app.example"})
    assert ok.status_code == 201
    assert csrf.allowed_origins() == {"https://a.example", "https://app.example"}
    null = await auth_client.post(PATH, json=BODY, headers={"Origin": "null"})
    assert null.status_code == 403


async def test_no_cors_headers(client):
    resp = await client.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in resp.headers
    pre = await client.options(
        PATH, headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}
    )
    assert "access-control-allow-origin" not in pre.headers
