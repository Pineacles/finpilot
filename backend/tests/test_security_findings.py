"""Gmail sender authentication, log hygiene, API key hashing, uploads,
XML hardening, ticker validation and extended settings encryption."""

import email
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
from app.services.gmail_poller import has_passing_dkim, sender_filter_is_safe, sender_matches
from app.services.market.prices import get_history, get_quote, is_valid_ticker


def _msg(from_hdr: str, auth_results: list[str]):
    lines = [f"Authentication-Results: {a}" for a in auth_results]
    raw = "\n".join(lines + [f"From: {from_hdr}", "Subject: x", "", "body"])
    return email.message_from_string(raw)


# ---- Gmail DKIM -----------------------------------------------------------


def test_dkim_pass_for_sender_domain():
    m = _msg(
        "Valiant <noreply@valiant.ch>",
        [
            "mx.google.com; dkim=pass header.i=@valiant.ch header.s=sel header.b=abc; spf=pass smtp.mailfrom=valiant.ch"
        ],
    )
    assert has_passing_dkim(m)


def test_dkim_fail_or_missing_rejected():
    assert not has_passing_dkim(
        _msg("a@valiant.ch", ["mx.google.com; dkim=fail header.i=@valiant.ch; spf=pass"])
    )
    assert not has_passing_dkim(_msg("a@valiant.ch", ["mx.google.com; spf=pass smtp.mailfrom=valiant.ch"]))
    assert not has_passing_dkim(_msg("a@valiant.ch", []))


def test_dkim_pass_for_other_domain_rejected():
    m = _msg("noreply@valiant.ch", ["mx.google.com; dkim=pass header.i=@evil.example header.s=s"])
    assert not has_passing_dkim(m)


def test_dkim_untrusted_authserv_rejected():
    m = _msg("noreply@valiant.ch", ["evil.example; dkim=pass header.i=@valiant.ch"])
    assert not has_passing_dkim(m)


def test_forged_header_below_gmail_header_is_ignored():
    m = _msg(
        "noreply@valiant.ch",
        [
            "mx.google.com; dkim=fail header.i=@valiant.ch",
            "mx.google.com; dkim=pass header.i=@valiant.ch",
        ],
    )
    assert not has_passing_dkim(m)


def test_sender_must_match_configured_filter():
    assert sender_matches(_msg("N <noreply@valiant.ch>", []), ["noreply@valiant.ch"])
    assert not sender_matches(_msg("noreply@valiant.ch.evil.example", []), ["noreply@valiant.ch"])
    assert sender_matches(_msg("x@valiant.ch", []), ["valiant.ch"])
    assert not sender_matches(_msg("x@notvaliant.ch", []), ["valiant.ch"])


# ---- IMAP filter injection --------------------------------------------------


@pytest.mark.parametrize("bad", ['a@b.ch" OR ALL', "a@b.ch\r\nA1 DELETE INBOX", "a\\b", "a\x00b", ""])
def test_sender_filter_rejects_dangerous_values(bad):
    assert not sender_filter_is_safe(bad)


def test_sender_filter_accepts_normal_values():
    assert sender_filter_is_safe("noreply@valiant.ch")


async def test_poll_logs_no_amounts_and_skips_unverified(db, user_id, monkeypatch, caplog):
    from app.services import gmail_poller

    raw = (
        b"From: noreply@valiant.ch\nAuthentication-Results: mx.google.com; spf=pass\n"
        b"Date: Mon, 02 Nov 2026 10:00:00 +0000\n\n"
        b"Belastung von CHF 30.02 auf dem Konto main. Neuer Saldo CHF 6'170.84."
    )

    class FakeIMAP:
        def __init__(self, *a, **k):
            pass

        def login(self, *a):
            pass

        def select(self, *a):
            pass

        def logout(self):
            pass

        def uid(self, cmd, _charset, *args):
            if cmd == "search":
                return "OK", [b"5"]
            return "OK", [(b"5", raw)]

    monkeypatch.setattr(gmail_poller.imaplib, "IMAP4_SSL", FakeIMAP)
    await settings_svc.set_setting(db, user_id, "gmail_address", "me@example.com")
    await settings_svc.set_setting(db, user_id, "gmail_app_password", "pw")

    await db.commit()
    caplog.set_level(logging.DEBUG, logger="app")
    result = await gmail_poller.poll_gmail(db, user_id)
    assert result["new_transactions"] == 0
    app_log = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    assert "skipped" in app_log
    assert "30.02" not in app_log and "6'170" not in app_log and "6170" not in app_log


async def test_poll_verified_mail_creates_txn_without_logging_amounts(db, user_id, monkeypatch, caplog):
    from app.services import gmail_poller

    raw = (
        b"From: noreply@valiant.ch\n"
        b"Authentication-Results: mx.google.com; dkim=pass header.i=@valiant.ch header.s=s\n"
        b"Date: Mon, 02 Nov 2026 10:00:00 +0000\n\n"
        b"Belastung von CHF 30.02 auf dem Konto main. Neuer Saldo CHF 6'170.84."
    )

    class FakeIMAP:
        def __init__(self, *a, **k):
            pass

        def login(self, *a):
            pass

        def select(self, *a):
            pass

        def logout(self):
            pass

        def uid(self, cmd, _charset, *args):
            if cmd == "search":
                return "OK", [b"5"]
            return "OK", [(b"5", raw)]

    monkeypatch.setattr(gmail_poller.imaplib, "IMAP4_SSL", FakeIMAP)
    await settings_svc.set_setting(db, user_id, "gmail_address", "me@example.com")
    await settings_svc.set_setting(db, user_id, "gmail_app_password", "pw")
    await db.commit()
    caplog.set_level(logging.DEBUG, logger="app")
    result = await gmail_poller.poll_gmail(db, user_id)
    assert result["new_transactions"] == 1
    app_log = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    assert app_log
    assert "30.02" not in app_log and "6'170" not in app_log and "6170" not in app_log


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
