"""Request body limits run before routing and auth, and never read more than they allow."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.core.body_limit import BodyLimitMiddleware
from app.core.config import settings
from app.main import create_app

CHUNK = 16 * 1024


class Recorder:
    """A fake ASGI client: streams `chunks` (or an endless body) and records the response."""

    def __init__(self, chunks: list[bytes] | None = None, endless: bool = False) -> None:
        self.chunks = list(chunks or [])
        self.endless = endless
        self.consumed = 0
        self.sent: list[dict[str, Any]] = []

    async def receive(self) -> dict[str, Any]:
        if self.endless:
            self.consumed += CHUNK
            return {"type": "http.request", "body": b"x" * CHUNK, "more_body": True}
        if not self.chunks:
            return {"type": "http.disconnect"}
        body = self.chunks.pop(0)
        self.consumed += len(body)
        return {"type": "http.request", "body": body, "more_body": bool(self.chunks)}

    async def send(self, message: dict[str, Any]) -> None:
        self.sent.append(message)

    @property
    def status(self) -> int:
        return next(m["status"] for m in self.sent if m["type"] == "http.response.start")


def scope(path: str, headers: dict[str, str]) -> dict[str, Any]:
    return {
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }


async def echo_app(sc: dict[str, Any], receive: Any, send: Any) -> None:
    """Reads the whole body like a framework would, then answers 200 with its size."""
    total = 0
    while True:
        message = await receive()
        total += len(message.get("body", b""))
        if not message.get("more_body"):
            break
    body = json.dumps({"size": total}).encode()
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": body})


def run(path: str, headers: dict[str, str], rec: Recorder):
    mw = BodyLimitMiddleware(echo_app)
    return mw(scope(path, headers), rec.receive, rec.send)


@pytest.mark.asyncio
async def test_oversized_content_length_is_refused_without_reading() -> None:
    rec = Recorder(endless=True)
    await run("/api/auth/login", {"content-type": "application/json", "content-length": "104857600"}, rec)
    assert rec.status == 413
    assert rec.consumed == 0


@pytest.mark.asyncio
async def test_chunked_oversized_json_is_aborted_early() -> None:
    rec = Recorder(endless=True)
    await run("/api/auth/login", {"content-type": "application/json"}, rec)
    assert rec.status == 413
    assert settings.MAX_BODY_BYTES < rec.consumed <= settings.MAX_BODY_BYTES + 2 * CHUNK


@pytest.mark.asyncio
async def test_lying_content_length_is_still_counted() -> None:
    rec = Recorder(endless=True)
    await run("/api/auth/login", {"content-type": "application/json", "content-length": "10"}, rec)
    assert rec.status == 413
    assert rec.consumed <= settings.MAX_BODY_BYTES + 2 * CHUNK


@pytest.mark.asyncio
async def test_small_json_passes() -> None:
    rec = Recorder([b'{"a": 1}'])
    await run("/api/auth/login", {"content-type": "application/json", "content-length": "8"}, rec)
    assert rec.status == 200


@pytest.mark.asyncio
async def test_ingest_path_has_the_small_cap() -> None:
    rec = Recorder([b"x" * (settings.MAX_INGEST_BODY_BYTES + 1)])
    await run("/api/ingest/notifications", {"content-type": "application/json"}, rec)
    assert rec.status == 413
    ok = Recorder([b"x" * settings.MAX_INGEST_BODY_BYTES])
    await run("/api/ingest/notifications", {"content-type": "application/json"}, ok)
    assert ok.status == 200


def multipart(size: int, parts: int = 1) -> tuple[bytes, str]:
    boundary = "bnd123"
    body = b""
    for i in range(parts):
        data = b"a" * (size if i == 0 else 1)
        body += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="f{i}"\r\n\r\n'.encode() + data + b"\r\n"
        )
    body += f"--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


@pytest.mark.asyncio
async def test_upload_path_accepts_up_to_its_cap_and_no_more() -> None:
    body, ctype = multipart(settings.MAX_STATEMENT_UPLOAD_BYTES)
    ok = Recorder([body[i : i + 1024 * 1024] for i in range(0, len(body), 1024 * 1024)])
    await run("/api/import/csv", {"content-type": ctype}, ok)
    assert ok.status == 200

    big = Recorder(endless=True)
    await run("/api/import/csv", {"content-type": ctype}, big)
    assert big.status == 413
    assert big.consumed <= settings.MAX_STATEMENT_UPLOAD_BYTES + 128 * 1024 + CHUNK


@pytest.mark.asyncio
async def test_broker_upload_cap_is_smaller() -> None:
    body, ctype = multipart(settings.MAX_BROKER_UPLOAD_BYTES + 200 * 1024)
    rec = Recorder([body])
    await run("/api/agent/portfolio/imports/commit", {"content-type": ctype}, rec)
    assert rec.status == 413


@pytest.mark.asyncio
async def test_multipart_on_a_non_upload_path_is_refused() -> None:
    body, ctype = multipart(10)
    rec = Recorder([body])
    await run("/api/auth/login", {"content-type": ctype}, rec)
    assert rec.status == 415
    assert rec.consumed == 0


@pytest.mark.asyncio
async def test_too_many_multipart_parts_are_refused() -> None:
    body, ctype = multipart(10, parts=settings.MAX_MULTIPART_PARTS + 5)
    rec = Recorder([body[i : i + 50] for i in range(0, len(body), 50)])  # delimiters straddle chunks
    await run("/api/import/csv", {"content-type": ctype}, rec)
    assert rec.status == 413
    body, ctype = multipart(10, parts=settings.MAX_MULTIPART_PARTS)
    rec = Recorder([body[i : i + 50] for i in range(0, len(body), 50)])
    await run("/api/import/csv", {"content-type": ctype}, rec)
    assert rec.status == 200


@pytest.mark.asyncio
async def test_full_app_rejects_oversized_anonymous_login_with_security_headers() -> None:
    app = create_app("test")
    rec = Recorder(endless=True)
    await app(scope("/api/auth/login", {"content-type": "application/json"}), rec.receive, rec.send)
    assert rec.status == 413
    start = next(m for m in rec.sent if m["type"] == "http.response.start")
    assert (b"x-content-type-options", b"nosniff") in start["headers"]
    assert rec.consumed <= settings.MAX_BODY_BYTES + 2 * CHUNK


@pytest.mark.asyncio
async def test_overlong_query_or_path_is_refused_with_414() -> None:
    sc = scope("/api/dashboard/transactions", {})
    sc["query_string"] = b"search=" + b"a" * 5000
    rec = Recorder([])
    await BodyLimitMiddleware(echo_app)(sc, rec.receive, rec.send)
    assert rec.status == 414
    rec = Recorder([])
    await BodyLimitMiddleware(echo_app)(scope("/api/" + "a" * 600, {}), rec.receive, rec.send)
    assert rec.status == 414


def test_qr_bill_scan_path_takes_a_small_multipart_upload() -> None:
    from app.core.body_limit import MULTIPART_OVERHEAD, QR_SCAN_UPLOAD_BYTES, limit_for

    lim = limit_for("/api/dashboard/qr-bills/scan")
    assert lim.multipart and lim.max_bytes == QR_SCAN_UPLOAD_BYTES + MULTIPART_OVERHEAD
    assert not limit_for("/api/dashboard/qr-bills/parse").multipart
    assert not limit_for("/api/dashboard/qr-bills").multipart
