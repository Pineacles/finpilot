"""`python -m app.cli check-config` reports the same problems startup would, per variable."""

import os
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet

BACKEND = Path(__file__).resolve().parents[2]
GOOD_DB = "postgresql+asyncpg://finpilot:Zk3vQm9xTt2LwPa7@db:5432/finpilot"


def check_config(**env: str) -> subprocess.CompletedProcess[str]:
    """Run the command in a fresh interpreter with only `env` set (no inherited settings)."""
    clean = {"PATH": os.environ.get("PATH", ""), **env}
    return subprocess.run(
        [sys.executable, "-m", "app.cli", "check-config"],
        cwd=BACKEND,
        env=clean,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_good_production_config_passes():
    result = check_config(
        ENVIRONMENT="production",
        DATABASE_URL=GOOD_DB,
        TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),
        APP_ORIGINS="https://finpilot.example.com",
    )
    assert result.returncode == 0, result.stderr
    assert "configuration ok" in result.stdout


def test_every_problem_is_named_and_exit_is_nonzero():
    result = check_config(
        ENVIRONMENT="production", COOKIE_SECURE="false", DATABASE_URL="postgresql+asyncpg://u:changeme@db/x"
    )
    assert result.returncode == 1
    for name in ("COOKIE_SECURE", "DATABASE_URL", "TOKEN_ENCRYPTION_KEY", "APP_ORIGINS"):
        assert name in result.stderr


def test_unparseable_value_names_the_variable():
    result = check_config(ENVIRONMENT="development", COOKIE_SECURE="maybe")
    assert result.returncode == 1
    assert "COOKIE_SECURE" in result.stderr


def test_unknown_environment_is_reported():
    result = check_config(ENVIRONMENT="staging")
    assert result.returncode == 1
    assert "ENVIRONMENT" in result.stderr


def test_warns_when_https_origin_but_proxy_headers_untrusted(monkeypatch):
    import io

    from app.cli import check_config

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("APP_ORIGINS", "https://finpilot.example.com")
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "false")
    out, err = io.StringIO(), io.StringIO()
    assert check_config.check(out, err) == 0
    assert "TRUST_PROXY_HEADERS" in err.getvalue() and "HSTS_ENABLED" in err.getvalue()
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
    err = io.StringIO()
    assert check_config.check(io.StringIO(), err) == 0
    assert "behind a reverse proxy" not in err.getvalue()
