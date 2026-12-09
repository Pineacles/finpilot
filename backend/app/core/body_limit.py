"""Request body limits that run before routing, auth and body parsing (pure ASGI middleware).

FastAPI parses a body before any dependency runs, so without this an anonymous client could
make Starlette spool a huge JSON or multipart body to memory or the RAM-backed /tmp for any
route. The limit is chosen per path from the settings:

- the exact upload paths get the statement or broker file cap (plus a little multipart
  overhead) and are the only paths that accept multipart at all;
- the phone notification endpoint gets a tiny cap;
- every other path gets the JSON/form cap.

A too-large Content-Length is answered with 413 before a single body byte is read; for
chunked or lying clients the streamed bytes are counted and the request is aborted.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings

INGEST_PATH = "/api/ingest/notifications"
# Path and query text are user input too (search terms, ids, symbols): no legitimate request needs more.
MAX_PATH_CHARS = 512
MAX_QUERY_BYTES = 4096
# Multipart framing and the small form fields next to the file.
MULTIPART_OVERHEAD = 64 * 1024

STATEMENT_UPLOAD_PATHS = frozenset(
    {
        "/api/import/csv",
        "/api/import/csv/preview",
        "/api/import/csv/mapped",
        "/api/imports",
        "/api/imports/preview",
        "/api/agent/imports",
        "/api/agent/imports/preview",
    }
)
# A photo or PDF of one QR-bill: the file is decoded in a sandboxed child.
QR_SCAN_PATH = "/api/dashboard/qr-bills/scan"
QR_SCAN_UPLOAD_BYTES = 8 * 1024 * 1024
BROKER_UPLOAD_PATHS = frozenset(
    {
        "/api/dashboard/portfolio/imports/preview",
        "/api/dashboard/portfolio/imports/commit",
        "/api/agent/portfolio/imports/preview",
        "/api/agent/portfolio/imports/commit",
    }
)


@dataclass(frozen=True)
class Limit:
    max_bytes: int
    multipart: bool


def limit_for(path: str) -> Limit:
    path = path.rstrip("/") or "/"
    if path in STATEMENT_UPLOAD_PATHS:
        return Limit(settings.MAX_STATEMENT_UPLOAD_BYTES + MULTIPART_OVERHEAD, True)
    if path in BROKER_UPLOAD_PATHS:
        return Limit(settings.MAX_BROKER_UPLOAD_BYTES + MULTIPART_OVERHEAD, True)
    if path == QR_SCAN_PATH:
        return Limit(QR_SCAN_UPLOAD_BYTES + MULTIPART_OVERHEAD, True)
    if path == INGEST_PATH:
        return Limit(settings.MAX_INGEST_BODY_BYTES, False)
    return Limit(settings.MAX_BODY_BYTES, False)


class _Exceeded(Exception):
    """Raised from the wrapped receive; the middleware turns it into a 413 or 400."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _boundary(content_type: str) -> bytes | None:
    for part in content_type.split(";")[1:]:
        key, _, value = part.strip().partition("=")
        if key.strip().lower() == "boundary":
            return value.strip().strip('"').encode("latin-1", "ignore") or None
    return None


class _Counter:
    """Counts streamed body bytes and multipart delimiters, raising when a limit is passed."""

    def __init__(self, limit: Limit, boundary: bytes | None, max_parts: Callable[[], int]) -> None:
        self.limit = limit
        self.seen = 0
        self.parts = 0
        self.delimiter = b"--" + boundary if boundary else None
        self.tail = b""
        self.max_parts = max_parts

    def feed(self, chunk: bytes) -> None:
        self.seen += len(chunk)
        if self.seen > self.limit.max_bytes:
            raise _Exceeded(413, "Request body too large")
        if self.delimiter is None:
            return
        window = self.tail + chunk
        self.parts += window.count(b"\r\n" + self.delimiter) + (
            1 if not self.tail and window.startswith(self.delimiter) else 0
        )
        self.tail = window[-(len(self.delimiter) + 1) :]
        if self.parts > self.max_parts() + 1:
            raise _Exceeded(413, "Too many multipart parts")


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        if (
            len(scope.get("path", "")) > MAX_PATH_CHARS
            or len(scope.get("query_string", b"")) > MAX_QUERY_BYTES
        ):
            await _respond(send, 414, "The request URL is too long")
            return
        limit = limit_for(scope.get("path", ""))
        content_type = headers.get(b"content-type", b"").decode("latin-1")
        is_multipart = content_type.lower().startswith("multipart/")
        if is_multipart and not limit.multipart:
            await _respond(send, 415, "This route does not accept file uploads")
            return
        declared = headers.get(b"content-length")
        if declared is not None:
            if not declared.isdigit():
                await _respond(send, 400, "Invalid Content-Length")
                return
            if int(declared) > limit.max_bytes:
                await _respond(send, 413, "Request body too large")
                return

        counter = _Counter(
            limit,
            _boundary(content_type) if is_multipart else None,
            lambda: settings.MAX_MULTIPART_PARTS,
        )
        state = _State()

        async def counted_receive() -> Message:
            if state.error is not None:
                raise state.error
            message = await receive()
            if message["type"] == "http.request":
                try:
                    counter.feed(message.get("body", b""))
                except _Exceeded as exc:
                    state.error = exc
                    raise
            return message

        async def guarded_send(message: Message) -> None:
            # The app may turn the aborted read into its own error response; ours replaces it.
            if state.error is not None and not state.responded:
                if message["type"] == "http.response.start":
                    state.responded = True
                    await _respond(send, state.error.status, state.error.detail)
                return
            if state.responded:
                return
            if message["type"] == "http.response.start":
                state.started = True
            await send(message)

        try:
            await self.app(scope, counted_receive, guarded_send)
        except _Exceeded as exc:
            if not state.started and not state.responded:
                state.responded = True
                await _respond(send, exc.status, exc.detail)


class _State:
    def __init__(self) -> None:
        self.error: _Exceeded | None = None
        self.started = False
        self.responded = False


async def _respond(send: Send, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
