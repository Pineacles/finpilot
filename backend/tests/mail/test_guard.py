"""Outbound guard: no internal probing through the mail host and port settings."""

from __future__ import annotations

import socket
import time

import pytest

from app.core.config import settings
from app.mail import guard, imap_client
from app.mail.imap_client import ImapConfig
from tests.mail.fakes import PASSWORD


def resolver(*addresses: str):
    def fake(host, port, *args, **kwargs):
        return [
            (socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port))
            for a in addresses
        ]

    return fake


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.9",
        "192.168.1.5",
        "169.254.169.254",
        "::1",
        "::ffff:10.0.0.1",
        "::ffff:127.0.0.1",
        "100.64.0.1",
        "0.0.0.0",  # noqa: S104
        "224.0.0.1",
        "fe80::1",
        "fd00::1",
    ],
)
def test_non_public_ip_literals_are_refused(address, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", resolver(address))
    with pytest.raises(guard.GuardRefused):
        guard.resolve_checked(address, 993)


def test_hostname_resolving_to_a_private_address_is_refused(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", resolver("10.0.0.7"))
    with pytest.raises(guard.GuardRefused):
        guard.resolve_checked("mail.example.com", 993)


def test_one_private_answer_among_public_ones_refuses_the_host(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", resolver("93.184.216.34", "192.168.0.2"))
    with pytest.raises(guard.GuardRefused):
        guard.resolve_checked("mail.example.com", 993)


def test_disallowed_port_is_refused_before_resolving(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("must not resolve")

    monkeypatch.setattr(socket, "getaddrinfo", boom)
    for port in (22, 25, 143, 6379, 80, 0, 70000):
        with pytest.raises(guard.GuardRefused):
            guard.resolve_checked("mail.example.com", port)


def test_port_allowlist_is_configurable(monkeypatch):
    monkeypatch.setattr(settings, "MAIL_ALLOWED_PORTS", "993, 1993")
    monkeypatch.setattr(socket, "getaddrinfo", resolver("93.184.216.34"))
    assert guard.resolve_checked("mail.example.com", 1993).port == 1993


def test_public_host_is_allowed_and_pinned(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", resolver("93.184.216.34"))
    dest = guard.resolve_checked("Mail.Example.com", 993)
    assert (dest.host, dest.address, dest.port) == ("Mail.Example.com", "93.184.216.34", 993)


def test_allowed_private_hosts_bypass_the_address_check(monkeypatch):
    monkeypatch.setattr(settings, "ALLOWED_PRIVATE_HOSTS", "dovecot")
    monkeypatch.setattr(socket, "getaddrinfo", resolver("10.0.0.5"))
    assert guard.resolve_checked("dovecot", 993).address == "10.0.0.5"
    with pytest.raises(guard.GuardRefused):
        guard.resolve_checked("other", 993)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "a b.example",
        "ex_ample.com",
        "-a.example",
        "a..example",
        "a.example/x",
        "a.example:993",
        "x" * 64 + ".example",
        "a" * 254,
        "é.example",
        "a\r\nb",
    ],
)
def test_invalid_host_syntax_is_refused(bad, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", resolver("93.184.216.34"))
    assert not guard.host_is_valid(bad)
    with pytest.raises(guard.GuardRefused):
        guard.resolve_checked(bad, 993)


def test_resolution_failure_is_a_refusal(monkeypatch):
    def fail(*a, **k):
        raise socket.gaierror("no such host")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    with pytest.raises(guard.GuardRefused):
        guard.resolve_checked("nowhere.example", 993)


def cfg(host: str, port: int = 993) -> ImapConfig:
    return ImapConfig(host=host, port=port, username="me@example.test", password=PASSWORD)


def test_default_client_never_opens_a_socket_for_a_refused_destination(monkeypatch):
    def no_connect(*a, **k):
        raise AssertionError("connected to a refused destination")

    monkeypatch.setattr(socket, "create_connection", no_connect)
    monkeypatch.setattr(socket, "getaddrinfo", resolver("127.0.0.1"))
    with pytest.raises(guard.GuardRefused):
        imap_client.default_client(cfg("localhost"))


def test_connection_goes_to_the_checked_address_with_the_host_as_tls_name(monkeypatch):
    seen = {}

    def fake_connect(address, timeout):
        seen["address"] = address
        raise ConnectionRefusedError

    monkeypatch.setattr(socket, "create_connection", fake_connect)
    monkeypatch.setattr(socket, "getaddrinfo", resolver("93.184.216.34"))
    with pytest.raises(ConnectionRefusedError):
        imap_client.default_client(cfg("mail.example.com"))
    assert seen["address"] == ("93.184.216.34", 993)  # pinned: no second resolution by name


def test_poll_reports_a_refusal_like_any_failed_connection(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", resolver("10.0.0.1"))
    with pytest.raises(imap_client.ImapFailure) as raised:
        imap_client.fetch_new(cfg("mail.example.com"), None, today=__import__("datetime").date(2026, 11, 11))
    assert raised.value.code == imap_client.REFUSED and raised.value.stage == "connect"


def test_connection_test_gives_the_same_answer_and_pace_for_refused_and_failed(monkeypatch):
    monkeypatch.setattr(imap_client, "MIN_FAILURE_S", 0.3)
    monkeypatch.setattr(socket, "getaddrinfo", resolver("10.0.0.1"))
    t0 = time.monotonic()
    guarded = imap_client.check_connection(cfg("mail.example.com"))
    guarded_s = time.monotonic() - t0

    monkeypatch.setattr(socket, "getaddrinfo", resolver("93.184.216.34"))

    def refuse(*a, **k):
        raise ConnectionRefusedError

    monkeypatch.setattr(socket, "create_connection", refuse)
    t0 = time.monotonic()
    failed = imap_client.check_connection(cfg("mail.example.com"))
    failed_s = time.monotonic() - t0
    assert guarded == failed and not guarded.ok
    assert guarded_s >= 0.3 and failed_s >= 0.3 and abs(guarded_s - failed_s) < 0.15


async def test_settings_reject_a_bad_host_or_port(auth_client):
    for values in ({"mail_imap_host": "10.0.0.1:22"}, {"mail_imap_host": "a b"}, {"mail_imap_port": "22"}):
        assert (await auth_client.put("/api/settings", json={"settings": values})).status_code == 400


async def test_connection_test_endpoint_is_rate_limited(auth_client):
    from app.core.ratelimit import limiter

    limiter.enabled = True
    limiter.reset()
    codes = [(await auth_client.post("/api/sync/mail/test")).status_code for _ in range(12)]
    assert codes[:10] == [200] * 10 and 429 in codes[10:]
