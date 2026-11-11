"""Guards against the removed Saxo broker integration creeping back in."""

from __future__ import annotations

from app.main import app
from app.services import settings as settings_svc


def test_no_saxo_routes() -> None:
    paths = [getattr(r, "path", "") for r in app.routes]
    offenders = [p for p in paths if "saxo" in p.lower() or "brokers" in p.lower()]
    assert offenders == []


def test_no_saxo_setting_keys() -> None:
    keys = (
        set(settings_svc.SETTING_KEYS)
        | settings_svc.ENCRYPTED_KEYS
        | settings_svc.SENSITIVE_KEYS
        | settings_svc.HIDDEN_KEYS
    )
    assert [k for k in keys if "saxo" in k.lower()] == []
