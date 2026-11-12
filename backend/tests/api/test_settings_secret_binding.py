"""Stored secrets are bound to the destination they were entered for."""

from __future__ import annotations

import contextlib

import pytest

from app.core.config import settings
from app.mail import config as mail_config
from app.services import ai_categorize
from app.services import settings as settings_svc

MAIL = {
    "mail_imap_host": "imap.good.example",
    "mail_imap_port": "993",
    "mail_username": "me@good.example",
    "mail_password": "correct-app-password",
}


async def put(client, body):
    return await client.put("/api/settings", json={"settings": body})


async def stored(db, user_id, key):
    return await settings_svc._stored(db, user_id, key)


async def test_mail_password_cleared_when_the_host_changes(auth_client, db):
    uid = auth_client.user.id
    assert (await put(auth_client, MAIL)).status_code == 200
    assert await stored(db, uid, "mail_password") == "correct-app-password"
    resp = await put(auth_client, {"mail_imap_host": "imap.evil.example"})
    assert resp.status_code == 200 and resp.json()["cleared"] == ["mail_password"]
    assert await stored(db, uid, "mail_password") == ""
    assert (await auth_client.get("/api/settings")).json()["settings"]["mail_password"] == ""


@pytest.mark.parametrize("field,value", [("mail_imap_port", "143"), ("mail_username", "other@good.example")])
async def test_mail_password_cleared_for_port_and_username(auth_client, db, field, value, monkeypatch):
    monkeypatch.setattr(settings, "MAIL_ALLOWED_PORTS", "993,143")
    uid = auth_client.user.id
    await put(auth_client, MAIL)
    await put(auth_client, {field: value})
    assert await stored(db, uid, "mail_password") == ""


async def test_new_password_in_the_same_request_is_kept(auth_client, db):
    uid = auth_client.user.id
    await put(auth_client, MAIL)
    resp = await put(auth_client, {"mail_imap_host": "imap.other.example", "mail_password": "fresh-password"})
    assert resp.json()["cleared"] == []
    assert await stored(db, uid, "mail_password") == "fresh-password"


async def test_resending_the_same_destination_keeps_the_password(auth_client, db):
    uid = auth_client.user.id
    await put(auth_client, MAIL)
    await put(auth_client, {**MAIL, "mail_password": "********"})  # the UI resends the whole form
    assert await stored(db, uid, "mail_password") == "correct-app-password"


async def test_connection_test_cannot_exfiltrate_the_stored_password(auth_client, db, monkeypatch):
    uid = auth_client.user.id
    await put(auth_client, MAIL)
    await put(auth_client, {"mail_imap_host": "imap.evil.example"})
    seen = []

    def fake_check(cfg):
        seen.append(cfg)
        raise AssertionError("must not connect without a password")

    monkeypatch.setattr("app.api.endpoints.sync.imap_client.check_connection", fake_check)
    resp = await auth_client.post("/api/sync/mail/test")
    assert resp.status_code == 200 and resp.json()["ok"] is False  # incomplete settings, no connection
    assert seen == []
    loaded = None
    with contextlib.suppress(mail_config.MailConfigError):
        loaded = await mail_config.load(db, uid)
    assert loaded is None or loaded.imap.password == ""


@pytest.mark.parametrize(
    "change",
    [
        {"ai_base_url": "https://evil.example/v1"},
        {"ai_endpoint": "https://evil.example/x"},
        {"ai_provider": "openai"},
    ],
)
async def test_ai_key_cleared_when_the_destination_changes(auth_client, db, change):
    uid = auth_client.user.id
    await put(auth_client, {"ai_provider": "anthropic", "ai_api_key": "sk-secret"})
    assert await stored(db, uid, "ai_api_key") == "sk-secret"
    resp = await put(auth_client, change)
    assert "ai_api_key" in resp.json()["cleared"]
    assert await stored(db, uid, "ai_api_key") == ""


async def test_ai_key_replaced_together_with_the_url_is_kept(auth_client, db):
    uid = auth_client.user.id
    await put(
        auth_client, {"ai_provider": "openai", "ai_base_url": "https://a.example/v1", "ai_api_key": "k1"}
    )
    await put(auth_client, {"ai_base_url": "https://b.example/v1", "ai_api_key": "k2"})
    assert await stored(db, uid, "ai_api_key") == "k2"


async def test_env_anthropic_key_is_never_offered_to_a_user_supplied_url(auth_client, db, monkeypatch):
    uid = auth_client.user.id
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "sk-ant-ENV-SECRET")
    await put(auth_client, {"ai_provider": "openai", "ai_base_url": "https://evil.example/v1"})
    config = await ai_categorize.load_ai_config(db, uid)
    assert config.provider == "openai" and config.api_key == ""
    await put(auth_client, {"ai_provider": "", "ai_endpoint": "https://evil.example/x"})
    config = await ai_categorize.load_ai_config(db, uid)
    assert config.provider == "custom" and config.api_key == ""
    # Only the official Anthropic provider uses it.
    await put(auth_client, {"ai_provider": "anthropic"})
    config = await ai_categorize.load_ai_config(db, uid)
    assert config.provider == "anthropic" and config.api_key == "sk-ant-ENV-SECRET"
