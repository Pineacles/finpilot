"""Log hygiene, API key hashing, uploads,
XML hardening, ticker validation and extended settings encryption."""

import io
import logging

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException, UploadFile
from sqlalchemy import select

from app.connectors.base import ParseOptions
from app.connectors.valiant_camt053 import parse_camt053
from app.core import crypto
from app.core.config import settings
from app.core.uploads import read_upload
from app.models.settings import UserSetting
from app.services import settings as settings_svc
from app.services.market.prices import get_history, get_quote, is_valid_ticker

# ---- Settings encryption ------------------------------------------------------


@pytest.mark.parametrize(
    "key",
    [
        "ai_api_key",
        "ai_auth_header",
        "agent_auth_header",
    ],
)
async def test_more_settings_encrypted(db, user_id, monkeypatch, key):
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    await settings_svc.set_setting(db, user_id, key, "secret-value")
    row = (await db.execute(select(UserSetting).where(UserSetting.key == key))).scalar_one()
    assert row.value.startswith(crypto.PREFIX)
    assert await settings_svc.get_setting(db, user_id, key) == "secret-value"
    row.value = "legacy-plain"
    await db.commit()
    assert await settings_svc.get_setting(db, user_id, key) == "legacy-plain"


async def test_legacy_alias_value_decrypted(db, user_id, monkeypatch):
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    await settings_svc.set_setting(db, user_id, "anthropic_api_key", "sk-old")
    assert await settings_svc.get_setting(db, user_id, "ai_api_key") == "sk-old"


def test_startup_warns_without_encryption_key(monkeypatch, caplog):
    from app import main

    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", "")
    with caplog.at_level(logging.WARNING):
        main._log_startup_warnings()
    assert "TOKEN_ENCRYPTION_KEY is empty" in caplog.text
    caplog.clear()
    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
    with caplog.at_level(logging.WARNING):
        main._log_startup_warnings()
    assert "TOKEN_ENCRYPTION_KEY" not in caplog.text


# ---- Uploads and XML -----------------------------------------------------------


async def test_upload_over_limit_is_413():
    f = UploadFile(file=io.BytesIO(b"x" * 2048), filename="a.csv")
    with pytest.raises(HTTPException) as e:
        await read_upload(f, max_bytes=1024)
    assert e.value.status_code == 413
    assert await read_upload(UploadFile(file=io.BytesIO(b"abc"), filename="a.csv"), max_bytes=1024) == b"abc"


def test_camt053_rejects_entity_bomb():
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
        "<Document><BkToCstmrStmt><Stmt>&b;</Stmt></BkToCstmrStmt></Document>"
    )
    with pytest.raises(ValueError):
        parse_camt053(bomb.encode(), ParseOptions())


def test_camt053_rejects_external_entity():
    xxe = (
        '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]><Document>&x;</Document>'
    )
    with pytest.raises(ValueError):
        parse_camt053(xxe.encode(), ParseOptions())


# ---- Tickers --------------------------------------------------------------------


@pytest.mark.parametrize("t", ["AAPL", "BRK-B", "NESN.SW", "^GSPC", "CHFEUR=X", "BTC-USD"])
def test_valid_tickers(t):
    assert is_valid_ticker(t)


@pytest.mark.parametrize("t", ["", "../x", "A/B", "A?x=1", "A#", "A B", "A%2F", "x" * 40, "A\n"])
def test_invalid_tickers(t):
    assert not is_valid_ticker(t)


async def test_invalid_ticker_makes_no_request(monkeypatch):
    import httpx

    from app.services.market import prices

    def boom(*a, **k):
        raise AssertionError("network call attempted")

    monkeypatch.setattr(httpx, "AsyncClient", boom)
    assert await get_quote("../../v7/finance") is None
    assert await get_history("a/b") == []
    assert prices is not None
