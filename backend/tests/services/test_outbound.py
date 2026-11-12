"""Guarded outbound HTTP for the AI endpoint: pinned address, no redirects, capped, bounded time."""

from __future__ import annotations

import asyncio
import logging
import socket

import httpx
import pytest

from app.services import ai_categorize, outbound
from app.services.url_guard import UnsafeURLError

_RealAsyncClient = httpx.AsyncClient
PUBLIC = "93.184.216.34"


def fake_dns(monkeypatch, *answers: list[str]):
    """Each lookup returns the next answer list; records how many lookups happened."""
    calls: list[str] = []

    async def getaddrinfo(self, host, port, **kw):
        calls.append(host)
        addrs = answers[min(len(calls) - 1, len(answers) - 1)]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port or 0)) for a in addrs]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", getaddrinfo)
    return calls


def fake_transport(monkeypatch, handler):
    seen: list[httpx.Request] = []

    def wrapped(request):
        seen.append(request)
        return handler(request)

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(wrapped)
        return _RealAsyncClient(*args, **kwargs)

    monkeypatch.setattr(outbound.httpx, "AsyncClient", factory)
    return seen


async def test_connects_to_the_checked_address_with_the_host_name_for_tls(monkeypatch):
    calls = fake_dns(monkeypatch, [PUBLIC], ["10.0.0.5"])  # a second answer would be a rebinding
    seen = fake_transport(monkeypatch, lambda r: httpx.Response(200, json={"ok": True}))
    data = await outbound.request_json("POST", "https://ai.example.test:8443/v1/x", field="f", json_body={})
    assert data == {"ok": True}
    assert len(calls) == 1  # resolved once, so no second lookup can redirect the connection
    request = seen[0]
    assert request.url.host == PUBLIC and request.url.port == 8443
    assert request.headers["host"] == "ai.example.test:8443"
    assert request.extensions["sni_hostname"] == "ai.example.test"


async def test_private_answer_is_refused_before_any_request(monkeypatch):
    fake_dns(monkeypatch, [PUBLIC, "10.0.0.5"])
    seen = fake_transport(monkeypatch, lambda r: httpx.Response(200, json={}))
    with pytest.raises(UnsafeURLError):
        await outbound.request_json("POST", "https://ai.example.test/x", field="f")
    assert seen == []


async def test_redirects_are_not_followed(monkeypatch):
    fake_dns(monkeypatch, [PUBLIC])
    seen = fake_transport(
        monkeypatch, lambda r: httpx.Response(302, headers={"location": "http://10.0.0.5/"})
    )
    with pytest.raises(outbound.OutboundStatusError) as err:
        await outbound.request_json("POST", "https://ai.example.test/x", field="f")
    assert err.value.status == 302
    assert len(seen) == 1


async def test_oversized_response_is_refused(monkeypatch):
    fake_dns(monkeypatch, [PUBLIC])
    fake_transport(monkeypatch, lambda r: httpx.Response(200, content=b"[" + b"1," * 2000 + b"1]"))
    with pytest.raises(outbound.OutboundError):
        await outbound.request_json("GET", "https://ai.example.test/x", field="f", max_bytes=1000)


async def test_slow_server_hits_the_deadline(monkeypatch):
    fake_dns(monkeypatch, [PUBLIC])

    async def slow(request):
        await asyncio.sleep(5)
        return httpx.Response(200, json={})

    fake_transport(monkeypatch, slow)
    with pytest.raises(TimeoutError):
        await outbound.request_json("GET", "https://ai.example.test/x", field="f", deadline=0.1)


async def test_log_lines_carry_no_merchant_names_or_model_output(monkeypatch, caplog):
    fake_dns(monkeypatch, [PUBLIC])
    secret_merchant = "Zzyzx Hairdresser"
    fake_transport(
        monkeypatch, lambda r: httpx.Response(200, json={"content": f"not json {secret_merchant}"})
    )
    config = ai_categorize.AiConfig(True, "custom", "", "m", "https://ai.example.test/c", "", "")
    chunk = [{"id": "1", "merchant": secret_merchant, "amount": "-5"}]
    with caplog.at_level(logging.DEBUG):
        results, _ = await ai_categorize._call_ai(config, "prompt", chunk)
        assert ai_categorize._parse_json_text(f"not json {secret_merchant}") == []
        assert ai_categorize._parse_ai_response({"content": f"x {secret_merchant}"}) == []
        ctx = await ai_categorize._search_merchant_context("https://search.example.test", [secret_merchant])
    assert results == [] and ctx == {}
    assert secret_merchant not in caplog.text
