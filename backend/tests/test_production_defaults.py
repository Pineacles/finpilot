"""Production defaults and hardening of configuration (D.6, D.7, D.8, D.9)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError
from sqlalchemy import select
from starlette.requests import Request

from app.core import crypto
from app.core.client_ip import get_client_ip
from app.core.config import Settings
from app.core.config import settings as live_settings
from app.core.ratelimit import PUBLIC_LIMIT, limiter
from app.main import create_app
from app.models.account import Account
from app.models.portfolio import StockPosition
from app.models.settings import UserSetting
from app.services import settings as settings_svc

KEY = Fernet.generate_key().decode()
GOOD = {
    "ENVIRONMENT": "production",
    "TOKEN_ENCRYPTION_KEY": KEY,
    "APP_ORIGINS": "https://finpilot.example.com",
    "COOKIE_SECURE": True,
    "DATABASE_URL": "postgresql+asyncpg://finpilot:Zk3vQm9xTt2LwPa7@db:5432/finpilot",
}


def build(**overrides: object) -> Settings:
    """Settings from explicit values only (no .env file, no inherited process env)."""
    return Settings(_env_file=None, **{**GOOD, **overrides})  # type: ignore[arg-type]


# ── defaults and the startup matrix ────────────────────────────────────────


def test_default_environment_is_production(monkeypatch):
    for name in ("ENVIRONMENT", "COOKIE_SECURE", "SQL_ECHO", "ALLOWED_PRIVATE_HOSTS", "TRUST_PROXY_HEADERS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEY", KEY)
    monkeypatch.setenv("APP_ORIGINS", "https://finpilot.example.com")
    monkeypatch.setenv("DATABASE_URL", GOOD["DATABASE_URL"])
    s = Settings(_env_file=None)
    assert s.ENVIRONMENT == "production"
    assert s.COOKIE_SECURE is True
    assert s.SQL_ECHO is False
    assert s.TRUST_PROXY_HEADERS is False
    assert s.ALLOWED_PRIVATE_HOSTS == ""
    assert s.DEFAULT_CURRENCY == "CHF"


def test_good_production_settings_start():
    assert build().ENVIRONMENT == "production"


@pytest.mark.parametrize("password", ["changeme", "finpilot_dev", "Password", "change-me-please", "postgres"])
def test_placeholder_database_password_refused_in_production(password):
    url = f"postgresql+asyncpg://finpilot:{password}@db:5432/finpilot"
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        build(DATABASE_URL=url)
    assert build(DATABASE_URL=url, ENVIRONMENT="development", COOKIE_SECURE=False)


@pytest.mark.parametrize("env", ["", "prod", "staging", "Production", "dev"])
def test_unknown_environment_refuses_to_start(env):
    with pytest.raises(ValidationError, match="ENVIRONMENT"):
        build(ENVIRONMENT=env)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"TOKEN_ENCRYPTION_KEY": ""}, "TOKEN_ENCRYPTION_KEY"),
        ({"TOKEN_ENCRYPTION_KEY": "   "}, "TOKEN_ENCRYPTION_KEY"),
        ({"TOKEN_ENCRYPTION_KEY": "not-a-fernet-key"}, "TOKEN_ENCRYPTION_KEY"),
        ({"TOKEN_ENCRYPTION_KEY": f"{KEY},garbage"}, "TOKEN_ENCRYPTION_KEY"),
        ({"APP_ORIGINS": ""}, "APP_ORIGINS is required"),
        ({"APP_ORIGINS": " , "}, "APP_ORIGINS is required"),
        ({"APP_ORIGINS": "http://finpilot.example.com"}, "APP_ORIGINS must contain only https"),
        ({"APP_ORIGINS": "https://a.example.com,http://b.example.com"}, "only https"),
        ({"APP_ORIGINS": "finpilot.example.com"}, "only https"),
        ({"APP_ORIGINS": "https://finpilot.example.com/app"}, "only https"),
        ({"COOKIE_SECURE": False}, "COOKIE_SECURE"),
        ({"SQL_ECHO": True}, "SQL_ECHO"),
    ],
)
def test_production_refuses_unsafe_settings(overrides, message):
    with pytest.raises(ValidationError, match=message):
        build(**overrides)


def test_startup_fails_without_encryption_key():
    with pytest.raises(ValidationError, match="TOKEN_ENCRYPTION_KEY is unusable: it is empty"):
        build(TOKEN_ENCRYPTION_KEY="")


def test_startup_fails_with_invalid_fernet_key():
    with pytest.raises(ValidationError, match="not a valid Fernet key"):
        build(TOKEN_ENCRYPTION_KEY="definitely-not-a-key")


def test_sql_echo_refused_in_production():
    with pytest.raises(ValidationError, match="SQL_ECHO=true is not allowed"):
        build(SQL_ECHO=True)
    assert build(ENVIRONMENT="development", SQL_ECHO=True).SQL_ECHO is True


def test_cookie_secure_false_refused_in_production():
    with pytest.raises(ValidationError, match="COOKIE_SECURE=false is allowed only"):
        build(COOKIE_SECURE=False)
    with pytest.raises(ValidationError, match="COOKIE_SECURE"):
        build(ENVIRONMENT="test", COOKIE_SECURE=False)


def test_all_problems_are_reported_together():
    with pytest.raises(ValidationError) as info:
        build(TOKEN_ENCRYPTION_KEY="", APP_ORIGINS="", COOKIE_SECURE=False, SQL_ECHO=True)
    text = str(info.value)
    for name in ("TOKEN_ENCRYPTION_KEY", "APP_ORIGINS", "COOKIE_SECURE", "SQL_ECHO"):
        assert name in text


def test_development_starts_with_relaxed_settings():
    s = Settings(
        _env_file=None,
        ENVIRONMENT="development",
        TOKEN_ENCRYPTION_KEY="",
        APP_ORIGINS="",
        COOKIE_SECURE=False,
    )
    assert s.ENVIRONMENT == "development"
    assert any("TOKEN_ENCRYPTION_KEY" in w for w in s.startup_warnings())


def test_test_environment_starts_without_secrets():
    assert Settings(_env_file=None, ENVIRONMENT="test", TOKEN_ENCRYPTION_KEY="", APP_ORIGINS="").COOKIE_SECURE


def test_invalid_key_is_refused_even_in_development():
    with pytest.raises(ValidationError, match="TOKEN_ENCRYPTION_KEY"):
        Settings(_env_file=None, ENVIRONMENT="development", TOKEN_ENCRYPTION_KEY="nope")


def test_engine_echo_follows_sql_echo_setting():
    from app.core.database import engine

    assert engine.echo is False


def test_no_plaintext_mode(monkeypatch):
    monkeypatch.setattr(live_settings, "TOKEN_ENCRYPTION_KEY", "")
    assert crypto.encryption_enabled() is False
    with pytest.raises(crypto.EncryptionNotConfigured):
        crypto.encrypt_value("secret")
    assert crypto.encrypt_value("") == ""


# ── docs, redoc, openapi ───────────────────────────────────────────────────


async def test_openapi_404_in_production(client):
    # The suite runs as ENVIRONMENT=test; anything but development has no docs.
    for path in ("/openapi.json", "/docs", "/redoc"):
        assert (await client.get(path)).status_code == 404, path
    prod = create_app("production")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=prod), base_url="https://t") as c:
        for path in ("/openapi.json", "/docs", "/redoc"):
            assert (await c.get(path)).status_code == 404, path


async def test_docs_open_in_development():
    dev = create_app("development")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=dev), base_url="http://t") as c:
        assert (await c.get("/openapi.json")).status_code == 200
        assert (await c.get("/docs")).status_code == 200
        assert (await c.get("/redoc")).status_code == 200


# ── agent docs need a key or a session ─────────────────────────────────────

AGENT_DOC_PATHS = ["/api/docs/agent", "/api/docs/agent/json", "/api/docs/agent/summary"]


@pytest.mark.parametrize("path", AGENT_DOC_PATHS)
async def test_agent_docs_require_credentials(client, path):
    assert (await client.get(path)).status_code == 401
    assert (await client.get(path, headers={"X-API-Key": "fp_bogus"})).status_code == 401


@pytest.mark.parametrize("path", AGENT_DOC_PATHS)
async def test_agent_docs_open_to_any_key_scope_and_sessions(path, agent_client, auth_client):
    for scope in ("read", "write", "ingest"):
        c = await agent_client(scope)
        assert (await c.get(path)).status_code == 200, scope
    assert (await auth_client.get(path)).status_code == 200


# ── secrets in the settings API ────────────────────────────────────────────

SECRET_VALUE = "sk-very-secret-value-0123456789"


async def test_secret_never_returned(auth_client, db):
    resp = await auth_client.put("/api/settings", json={"settings": {"ai_api_key": SECRET_VALUE}})
    assert resp.status_code == 200
    got = await auth_client.get("/api/settings")
    assert got.json()["settings"]["ai_api_key"] == settings_svc.MASK == "********"
    assert SECRET_VALUE not in got.text
    assert SECRET_VALUE[:4] not in got.json()["settings"]["ai_api_key"]
    stored = (await db.execute(select(UserSetting).where(UserSetting.key == "ai_api_key"))).scalar_one()
    assert stored.is_secret is True
    assert stored.value.startswith(crypto.PREFIX)
    assert SECRET_VALUE not in stored.value
    for group in ("ai_auth_header", "agent_auth_header", "gmail_app_password"):
        assert got.json()["settings"][group] == ""


async def test_put_placeholder_keeps_secret(auth_client, db):
    await auth_client.put("/api/settings", json={"settings": {"ai_api_key": SECRET_VALUE}})
    for placeholder in ("********", ""):
        resp = await auth_client.put("/api/settings", json={"settings": {"ai_api_key": placeholder}})
        assert resp.status_code == 200
        assert "ai_api_key" not in resp.json()["updated"]
    assert await settings_svc.get_setting(db, auth_client.user.id, "ai_api_key") == SECRET_VALUE


async def test_delete_clears_a_secret(auth_client):
    await auth_client.put("/api/settings", json={"settings": {"ai_api_key": SECRET_VALUE}})
    assert (await auth_client.delete("/api/settings/ai_api_key")).status_code == 200
    assert (await auth_client.get("/api/settings")).json()["settings"]["ai_api_key"] == ""
    assert (await auth_client.delete("/api/settings/no_such_key")).status_code == 404


async def test_storing_a_secret_without_key_is_a_clean_error(auth_client, monkeypatch):
    monkeypatch.setattr(live_settings, "TOKEN_ENCRYPTION_KEY", "")
    resp = await auth_client.put("/api/settings", json={"settings": {"ai_api_key": SECRET_VALUE}})
    assert resp.status_code == 503
    assert "TOKEN_ENCRYPTION_KEY" in resp.json()["detail"]


async def test_is_secret_has_no_silent_default(db, user):
    owner = await user()
    db.add(UserSetting(user_id=owner.id, key="ai_model", value="x"))
    with pytest.raises(Exception, match="is_secret"):
        await db.flush()
    await db.rollback()


def test_secret_registry():
    assert settings_svc.is_secret("gmail_app_password")
    assert not settings_svc.is_secret("ai_model")
    assert settings_svc.is_unchanged_secret("ai_api_key", "********")
    assert not settings_svc.is_unchanged_secret("ai_model", "")


# ── API response headers ───────────────────────────────────────────────────


async def test_api_security_headers_present(client):
    resp = await client.get("/health")
    assert resp.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["x-request-id"]
    other = await client.get("/health")
    assert other.headers["x-request-id"] != resp.headers["x-request-id"]
    denied = await client.get("/api/settings")
    assert denied.status_code == 401
    assert denied.headers["x-content-type-options"] == "nosniff"


# ── trusted proxy ──────────────────────────────────────────────────────────


def _req(peer: str, headers: dict[str, str]) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "headers": raw, "client": (peer, 1)})


def test_forwarded_ip_ignored_unless_peer_is_private(monkeypatch):
    monkeypatch.setattr(live_settings, "TRUST_PROXY_HEADERS", True)
    fwd = {"CF-Connecting-IP": "1.1.1.1"}
    assert get_client_ip(_req("127.0.0.1", fwd)) == "1.1.1.1"
    assert get_client_ip(_req("172.18.0.4", fwd)) == "1.1.1.1"
    assert get_client_ip(_req("::1", fwd)) == "1.1.1.1"
    assert get_client_ip(_req("8.8.4.4", fwd)) == "8.8.4.4"
    assert get_client_ip(_req("::ffff:8.8.4.4", fwd)) == "::ffff:8.8.4.4"


def test_forwarded_ip_ignored_when_flag_is_off(monkeypatch):
    monkeypatch.setattr(live_settings, "TRUST_PROXY_HEADERS", False)
    assert get_client_ip(_req("127.0.0.1", {"CF-Connecting-IP": "1.1.1.1"})) == "127.0.0.1"


def test_warning_when_proxy_trust_on_and_bind_not_loopback(caplog):
    s = build(TRUST_PROXY_HEADERS=True, BIND_HOST="192.0.2.10")
    assert any("not loopback" in w for w in s.startup_warnings())
    assert not any(
        "not loopback" in w for w in build(TRUST_PROXY_HEADERS=True, BIND_HOST="127.0.0.1").startup_warnings()
    )
    assert not any(
        "not loopback" in w
        for w in build(TRUST_PROXY_HEADERS=False, BIND_HOST="192.0.2.10").startup_warnings()
    )


def test_warning_for_allowed_private_hosts_in_production():
    assert any("SSRF" in w for w in build(ALLOWED_PRIVATE_HOSTS="ollama").startup_warnings())
    assert not any("SSRF" in w for w in build().startup_warnings())


async def test_lifespan_logs_warnings(monkeypatch, caplog):
    monkeypatch.setattr(live_settings, "TRUST_PROXY_HEADERS", True)
    monkeypatch.setattr(live_settings, "BIND_HOST", "192.0.2.10")
    from app.main import _log_startup_warnings

    with caplog.at_level(logging.WARNING):
        _log_startup_warnings()
    assert "not loopback" in caplog.text


# ── public portfolio share ─────────────────────────────────────────────────

TOKEN = "t" * 43


async def _shared_portfolio(db, user):
    owner = await user(public_portfolio=True, public_share_token=TOKEN)
    acct = Account(user_id=owner.id, name="Portfolio", kind="broker", currency="USD")
    db.add(acct)
    await db.flush()
    db.add(
        StockPosition(
            user_id=owner.id,
            account_id=acct.id,
            symbol="AAPL",
            name="AAPL",
            quantity=1,
            avg_cost_price=1,
            currency="USD",
        )
    )
    await db.flush()
    return owner


async def test_public_limit_and_days_are_bounded(client, db, user):
    await _shared_portfolio(db, user)
    base = f"/api/public/portfolio/{TOKEN}"
    assert (await client.get(f"{base}/trades?limit=500")).status_code == 200
    for bad in ("501", "0", "-1", "abc"):
        assert (await client.get(f"{base}/trades?limit={bad}")).status_code == 422, bad
    assert (await client.get(f"{base}/history?days=3650")).status_code == 200
    for bad in ("3651", "0", "-5"):
        assert (await client.get(f"{base}/history?days={bad}")).status_code == 422, bad


async def test_public_chart_serves_only_shared_tickers(client, db, user, monkeypatch):
    await _shared_portfolio(db, user)
    calls: list[str] = []

    async def fake_history(ticker, range="1y", interval="1d"):
        calls.append(ticker)
        return [{"t": datetime.now(UTC).isoformat(), "c": 1}]

    monkeypatch.setattr("app.api.endpoints.portfolio_sharing.get_history", fake_history)
    base = f"/api/public/portfolio/{TOKEN}/chart"
    assert (await client.get(f"{base}/TSLA")).status_code == 404
    assert (await client.get(f"{base}/%5EGSPC")).status_code == 404
    assert calls == []
    ok = await client.get(f"{base}/aapl")
    assert ok.status_code == 200
    assert ok.json()["ticker"] == "AAPL"
    assert calls == ["AAPL"]
    assert (await client.get(f"{base}/AAPL?interval=bogus")).status_code == 400
    assert (await client.get(f"{base}/AAPL?range=bogus")).status_code == 400


async def test_public_routes_are_rate_limited(client, db, user):
    await _shared_portfolio(db, user)
    limiter.enabled = True
    limiter.reset()
    assert PUBLIC_LIMIT == "60/minute"
    url = f"/api/public/portfolio/{TOKEN}/live-prices"
    codes = [(await client.get(url)).status_code for _ in range(61)]
    assert 429 not in codes[:60]
    assert codes[60] == 429
