"""The one place that talks to Yahoo Finance's chart endpoint.

A single shared async client per event loop (connection reuse) and a semaphore
that bounds in-flight requests. Callers keep their own parsing and their own
failure handling; they catch exceptions and degrade to a stale value.
"""

import asyncio
import re
import weakref
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart"
MAX_CONCURRENCY = 4
DEFAULT_TIMEOUT = 10.0
_HEADERS = {"User-Agent": "Mozilla/5.0"}


# Yahoo symbols: letters, digits and . - ^ = (e.g. BRK-B, NESN.SW, ^GSPC, CHFEUR=X). Anything
# else (slashes, ?, #, %, whitespace) could redirect the request to another Yahoo path, so it
# is refused before a URL is built.
_TICKER_RE = re.compile(r"^[A-Za-z0-9^][A-Za-z0-9.^=\-]{0,19}$")


def is_valid_ticker(ticker: str) -> bool:
    return isinstance(ticker, str) and bool(_TICKER_RE.fullmatch(ticker))


@dataclass
class _Shared:
    client: httpx.AsyncClient
    semaphore: asyncio.Semaphore


# An asyncio.Semaphore and an httpx client belong to one event loop, so the
# shared pair is kept per running loop (one in production, one per test).
_shared: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _Shared]" = weakref.WeakKeyDictionary()


def _get_shared() -> _Shared:
    loop = asyncio.get_running_loop()
    shared = _shared.get(loop)
    if shared is None:
        shared = _Shared(
            client=httpx.AsyncClient(timeout=DEFAULT_TIMEOUT, headers=_HEADERS),
            semaphore=asyncio.Semaphore(MAX_CONCURRENCY),
        )
        _shared[loop] = shared
    return shared


def describe_error(exc: BaseException) -> str:
    """Log-safe description: the exception class only, never its message, which
    can embed the full request URL."""
    return type(exc).__name__


async def chart_get(
    symbol: str, params: dict[str, Any], timeout_s: float = DEFAULT_TIMEOUT
) -> httpx.Response:
    """GET the chart endpoint for a symbol. A symbol that is not a plain ticker raises ValueError
    before any request; the path segment is percent-encoded. Raises httpx errors."""
    if not is_valid_ticker(symbol):
        raise ValueError("invalid ticker")
    shared = _get_shared()
    async with shared.semaphore:
        return await shared.client.get(
            f"{CHART_URL}/{quote(symbol, safe='')}", params=params, timeout=timeout_s
        )
