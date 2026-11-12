"""Guarded outbound HTTP for user-supplied URLs (AI and search backends).

Same rules as the mail reader's guard (`app.mail.guard`): the host is resolved once, every
answer must be public (unless the host is in ALLOWED_PRIVATE_HOSTS), and the connection goes to
the address that was checked, with the TLS server name and the Host header set to the host name,
so a second DNS answer cannot redirect it (no rebinding window). Redirects are never followed,
the whole call has a deadline, and the response body is capped.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.services.url_guard import UnsafeURLError, _allowed_private_hosts, _is_unsafe_ip

MAX_RESPONSE_BYTES = 1024 * 1024
TOTAL_TIMEOUT_SECONDS = 60.0
_CHUNK = 64 * 1024


class OutboundError(Exception):
    """The call failed in a way the caller reports with a fixed text (no server content)."""


class OutboundStatusError(OutboundError):
    def __init__(self, status: int) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status


@dataclass(frozen=True, slots=True)
class PinnedTarget:
    url: str  # the original URL with the checked address as host
    host_header: str  # host[:port] as the user wrote it
    server_name: str | None  # TLS server name (https only)


def _bracket(address: str) -> str:
    return f"[{address}]" if ":" in address else address


async def resolve_pinned(url: str, *, field: str) -> PinnedTarget:
    """Check `url` like `assert_public_http_url` and pin it to the address that was checked."""
    if not url:
        raise UnsafeURLError(f"{field}: URL is required")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeURLError(f"{field}: URL scheme must be http or https")
    host = parts.hostname
    if not host:
        raise UnsafeURLError(f"{field}: URL must include a host")
    port = parts.port
    allowed_private = host.lower() in _allowed_private_hosts()
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port or (443 if parts.scheme == "https" else 80))
    except OSError as exc:
        raise UnsafeURLError(f"{field}: could not resolve the host") from exc
    addresses: list[str] = []
    for _family, _type, _proto, _canon, sockaddr in infos:
        address = str(sockaddr[0]).split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise UnsafeURLError(f"{field}: the host resolved to an unusable address") from exc
        if not allowed_private and _is_unsafe_ip(ip):
            raise UnsafeURLError(f"{field}: the host resolves to a non-public address")
        addresses.append(address)
    if not addresses:
        raise UnsafeURLError(f"{field}: the host did not resolve to any address")
    netloc = _bracket(addresses[0]) + (f":{port}" if port else "")
    pinned = urlunsplit((parts.scheme, netloc, parts.path, parts.query, ""))
    host_header = host if not port else f"{host}:{port}"
    return PinnedTarget(pinned, host_header, host if parts.scheme == "https" else None)


async def _read_capped(response: httpx.Response, max_bytes: int) -> bytes:
    declared = response.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > max_bytes:
        raise OutboundError("response too large")
    buf = bytearray()
    async for chunk in response.aiter_bytes(_CHUNK):
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise OutboundError("response too large")
    return bytes(buf)


async def request_json(
    method: str,
    url: str,
    *,
    field: str,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    params: dict[str, str] | None = None,
    max_bytes: int = MAX_RESPONSE_BYTES,
    deadline: float = TOTAL_TIMEOUT_SECONDS,
) -> Any:
    """One guarded request answered with parsed JSON. Raises UnsafeURLError, OutboundError or
    OutboundStatusError (3xx counts: redirects are not followed)."""
    target = await resolve_pinned(url, field=field)
    send_headers = {**(headers or {}), "Host": target.host_header}
    extensions = {"sni_hostname": target.server_name} if target.server_name else {}
    request_timeout = httpx.Timeout(min(deadline, 30.0))
    async with asyncio.timeout(deadline):
        async with httpx.AsyncClient(
            timeout=request_timeout, follow_redirects=False, trust_env=False
        ) as client:
            request = client.build_request(
                method,
                target.url,
                headers=send_headers,
                json=json_body,
                params=params,
                extensions=extensions,
            )
            response = await client.send(request, stream=True)
            try:
                if response.status_code >= 300:
                    raise OutboundStatusError(response.status_code)
                body = await _read_capped(response, max_bytes)
            finally:
                await response.aclose()
    try:
        return json.loads(body)
    except ValueError as exc:
        raise OutboundError("the response is not JSON") from exc
