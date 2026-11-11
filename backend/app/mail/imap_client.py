"""Blocking IMAP access over TLS. Called only through `asyncio.to_thread` (see `reader`).

Read only: the folder is opened with EXAMINE and messages are fetched with `BODY.PEEK[]`, so
nothing is marked read, moved or deleted. Every socket operation has a timeout and the whole
call has a deadline. Errors are reduced to fixed codes (`ImapFailure.code`): server responses
can contain mailbox data and are never copied into messages, logs or API results.
"""

from __future__ import annotations

import datetime as dt
import imaplib
import re
import socket
import ssl
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.mail import guard
from app.mail.dkim import sender_is_safe

SOCKET_TIMEOUT_S = 30
DEADLINE_S = 120  # whole poll, between two server calls
MAX_MESSAGE_BYTES = 2 * 1024 * 1024  # larger mails are skipped, never downloaded
MAX_PER_POLL = 100  # the rest follows on the next poll (the cursor only moves past processed mail)
RESCAN_DAYS = 14  # first read of a folder and after a UIDVALIDITY change

# Fixed failure codes. These, and only these, reach logs, the cursor and the API.
DNS, REFUSED, TLS, TIMEOUT, AUTH, FOLDER, PROTOCOL, CONFIG, UNKNOWN = (
    "dns",
    "refused",
    "tls",
    "timeout",
    "auth",
    "folder",
    "protocol",
    "config",
    "unknown",
)
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_SIZE = re.compile(rb"UID (\d+)|RFC822\.SIZE (\d+)")


class ImapFailure(Exception):
    """A failed IMAP operation; `code` is one of the fixed codes above, the message is generic."""

    def __init__(self, code: str, stage: str) -> None:
        super().__init__(f"IMAP {stage} failed: {code}")
        self.code = code
        self.stage = stage


@dataclass(frozen=True, slots=True)
class ImapConfig:
    host: str
    port: int
    username: str
    password: str = field(repr=False)
    folder: str = "INBOX"
    senders: tuple[str, ...] = ()  # server-side search hint only; the reader re-checks every From
    timeout_s: int = SOCKET_TIMEOUT_S


@dataclass(frozen=True, slots=True)
class CursorState:
    uidvalidity: int
    last_uid: int  # 0: nothing read yet, scan the last RESCAN_DAYS days


@dataclass(frozen=True, slots=True)
class FetchedMessage:
    uid: int
    raw: bytes | None  # None when skipped
    skipped: str | None = None  # fixed reason: "too_large", "unreadable"


@dataclass(slots=True)
class FetchResult:
    uidvalidity: int
    uidnext: int  # 0 when the server did not say
    reset: bool  # UIDVALIDITY changed (or first read): the days window was scanned
    messages: list[FetchedMessage] = field(default_factory=list)
    more: bool = False  # more matching mail is waiting beyond MAX_PER_POLL
    failure: ImapFailure | None = None  # a failure after some messages were already fetched


ClientFactory = Callable[[ImapConfig], Any]


def _plain(value: str) -> bool:
    return bool(value) and not any(ord(c) < 32 or ord(c) == 127 for c in value)


def config_is_safe(cfg: ImapConfig) -> bool:
    """No control characters (CR/LF would inject IMAP commands), no quote or backslash in the
    folder (it goes into a quoted string), a usable port."""
    return (
        _plain(cfg.host)
        and _plain(cfg.username)
        and _plain(cfg.password)
        and _plain(cfg.folder)
        and '"' not in cfg.folder
        and "\\" not in cfg.folder
        and 0 < cfg.port < 65536
    )


def _classify(exc: BaseException) -> str:
    if isinstance(exc, guard.GuardRefused):
        return REFUSED  # indistinguishable from a refused connection: no probing oracle
    if isinstance(exc, ssl.SSLError):
        return TLS
    if isinstance(exc, socket.gaierror):
        return DNS
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return TIMEOUT
    if isinstance(exc, ConnectionRefusedError):
        return REFUSED
    if isinstance(exc, imaplib.IMAP4.error):
        return PROTOCOL
    if isinstance(exc, OSError):
        return REFUSED
    return UNKNOWN


class _PinnedImap(imaplib.IMAP4_SSL):
    """IMAP over TLS that connects to an address the guard already checked, while TLS still verifies
    the certificate against the configured host name."""

    def __init__(self, destination: guard.Destination, timeout: int) -> None:
        self._pinned = destination.address
        super().__init__(
            destination.host, destination.port, ssl_context=ssl.create_default_context(), timeout=timeout
        )

    def _create_socket(self, timeout: float | None) -> ssl.SSLSocket:
        sock = socket.create_connection((self._pinned, self.port), timeout)
        wrapped: ssl.SSLSocket = self.ssl_context.wrap_socket(sock, server_hostname=self.host)
        return wrapped


def default_client(cfg: ImapConfig) -> imaplib.IMAP4_SSL:
    """Guard the destination, then connect over TLS to the checked address."""
    return _PinnedImap(guard.resolve_checked(cfg.host, cfg.port), cfg.timeout_s)


def search_date(day: dt.date) -> str:
    """IMAP date (`01-Nov-2026`) without locale dependence."""
    return f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"


def _from_criteria(senders: Sequence[str]) -> str:
    """`FROM "a"` or the nested prefix form `OR FROM "a" OR FROM "b" FROM "c"`; "" without senders.

    Every sender must pass `sender_is_safe` (plain ASCII address characters), so it cannot close
    the quote or inject another command; anything else raises `ValueError`.
    """
    if any(not sender_is_safe(s) for s in senders):
        raise ValueError("unsafe sender")
    keys = [f'FROM "{s.lstrip("@")}"' for s in senders]
    if not keys:
        return ""
    expr = keys[-1]
    for key in reversed(keys[:-1]):
        expr = f"OR {key} {expr}"
    return expr


def build_search(senders: Sequence[str], cursor: CursorState | None, today: dt.date) -> str:
    """Search criteria: new UIDs after the cursor, or the last RESCAN_DAYS days for a fresh cursor."""
    if cursor is None or cursor.last_uid <= 0:
        base = f"SINCE {search_date(today - dt.timedelta(days=RESCAN_DAYS))}"
    else:
        base = f"UID {cursor.last_uid + 1}:*"
    froms = _from_criteria(senders)
    return f"{base} ({froms})" if froms else base


def _untagged_int(client: Any, code: str) -> int:
    _typ, data = client.response(code)
    for item in data or []:
        if isinstance(item, bytes) and item.strip().isdigit():
            return int(item.strip())
    return 0


def _open_readonly(client: Any, cfg: ImapConfig) -> None:
    try:
        client.login(cfg.username, cfg.password)
    except imaplib.IMAP4.error as exc:
        raise ImapFailure(AUTH, "login") from exc
    try:
        typ, _ = client.select(f'"{cfg.folder}"', readonly=True)  # EXAMINE
    except imaplib.IMAP4.error as exc:
        raise ImapFailure(FOLDER, "select") from exc
    if typ != "OK":
        raise ImapFailure(FOLDER, "select")


def _sizes(client: Any, uids: Sequence[int]) -> dict[int, int]:
    typ, data = client.uid("FETCH", ",".join(map(str, uids)), "(RFC822.SIZE)")
    if typ != "OK":
        raise ImapFailure(PROTOCOL, "size")
    sizes: dict[int, int] = {}
    for item in data or []:
        line = item[0] if isinstance(item, tuple) else item
        if not isinstance(line, bytes):
            continue
        uid = size = None
        for match in _SIZE.finditer(line):
            uid = int(match.group(1)) if match.group(1) else uid
            size = int(match.group(2)) if match.group(2) else size
        if uid is not None and size is not None:
            sizes[uid] = size
    return sizes


def _body(client: Any, uid: int) -> bytes | None:
    typ, data = client.uid("FETCH", str(uid), "(BODY.PEEK[])")
    if typ != "OK":
        raise ImapFailure(PROTOCOL, "fetch")
    for item in data or []:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
            return item[1]
    return None


def _close(client: Any) -> None:
    for step in ("close", "logout"):
        try:
            getattr(client, step)()
        except (imaplib.IMAP4.error, OSError):
            break  # EXAMINE needs no CLOSE; a dead socket is not worth reporting


def fetch_new(
    cfg: ImapConfig,
    cursor: CursorState | None,
    *,
    today: dt.date,
    factory: ClientFactory | None = None,
    max_per_poll: int = MAX_PER_POLL,
    max_bytes: int = MAX_MESSAGE_BYTES,
) -> FetchResult:
    """Fetch the mail that matches the senders and is new since `cursor`. Synchronous.

    A changed UIDVALIDITY (or no cursor) scans the last RESCAN_DAYS days again; the caller's
    idempotency by Message-ID prevents duplicates. Messages are returned in ascending UID order.
    Raises `ImapFailure` when nothing could be read; a failure after some messages were fetched
    comes back in `FetchResult.failure` so the caller keeps the earlier ones.
    """
    deadline = time.monotonic() + DEADLINE_S
    if not config_is_safe(cfg):
        raise ImapFailure(CONFIG, "config")
    try:
        criteria = build_search(cfg.senders, cursor, today)
    except ValueError as exc:
        raise ImapFailure(CONFIG, "search") from exc
    try:
        client = (factory or default_client)(cfg)
    except (OSError, imaplib.IMAP4.error, guard.GuardRefused) as exc:
        raise ImapFailure(_classify(exc), "connect") from exc
    try:
        return _fetch(client, cfg, cursor, criteria, deadline, max_per_poll, max_bytes)
    except ImapFailure:
        raise
    except (OSError, imaplib.IMAP4.error) as exc:
        raise ImapFailure(_classify(exc), "session") from exc
    finally:
        _close(client)


def _fetch(
    client: Any,
    cfg: ImapConfig,
    cursor: CursorState | None,
    criteria: str,
    deadline: float,
    max_per_poll: int,
    max_bytes: int,
) -> FetchResult:
    _open_readonly(client, cfg)
    validity = _untagged_int(client, "UIDVALIDITY")
    if validity <= 0:
        raise ImapFailure(PROTOCOL, "select")
    uidnext = _untagged_int(client, "UIDNEXT")
    reset = cursor is None or cursor.uidvalidity != validity
    if reset:
        cursor = CursorState(validity, 0)
    assert cursor is not None
    result = FetchResult(uidvalidity=validity, uidnext=uidnext, reset=reset)
    typ, data = client.uid("SEARCH", criteria)
    if typ != "OK":
        raise ImapFailure(PROTOCOL, "search")
    found = sorted(
        {int(u) for part in data or [] if isinstance(part, bytes) for u in part.split() if u.isdigit()}
    )
    # `N:*` always includes the highest UID even when it is below N.
    found = [u for u in found if u > cursor.last_uid]
    result.more = len(found) > max_per_poll
    found = found[:max_per_poll]
    if not found:
        return result
    sizes = _sizes(client, found)
    try:
        for uid in found:
            if time.monotonic() > deadline:
                raise ImapFailure(TIMEOUT, "deadline")
            if uid not in sizes:
                result.messages.append(FetchedMessage(uid, None, "unreadable"))
            elif sizes[uid] > max_bytes:
                result.messages.append(FetchedMessage(uid, None, "too_large"))
            else:
                raw = _body(client, uid)
                result.messages.append(FetchedMessage(uid, raw, None if raw is not None else "unreadable"))
    except ImapFailure as failure:
        result.failure = failure
    except (OSError, imaplib.IMAP4.error) as exc:
        result.failure = ImapFailure(_classify(exc), "fetch")
    return result


@dataclass(frozen=True, slots=True)
class ConnectionReport:
    ok: bool
    stage: str  # connect | login | select | done
    error_class: str | None  # one of the fixed codes
    message: str  # fixed text, never server output


_MESSAGES = {
    DNS: "The server name could not be resolved.",
    REFUSED: "The server refused or dropped the connection.",
    TLS: "The TLS handshake failed or the certificate is not valid for this host.",
    TIMEOUT: "The server did not answer in time.",
    AUTH: "The server rejected the user name or password.",
    FOLDER: "The folder could not be opened.",
    PROTOCOL: "The server answered in an unexpected way.",
    CONFIG: "The mail settings are incomplete or invalid.",
    UNKNOWN: "The connection failed.",
}


MIN_FAILURE_S = 1.0  # a failed test always takes at least this long: a guard refusal is not faster


def _failed(started: float, stage: str, code: str) -> ConnectionReport:
    remaining = MIN_FAILURE_S - (time.monotonic() - started)
    if remaining > 0:
        time.sleep(remaining)
    return ConnectionReport(False, stage, code, _MESSAGES[code])


def check_connection(cfg: ImapConfig, *, factory: ClientFactory | None = None) -> ConnectionReport:
    """Connect, log in and open the folder read only. Reports success or a fixed failure text.

    Blocking; call through `asyncio.to_thread`. Failures are padded to a minimum duration so a
    destination refused by the guard cannot be told apart from a failed connection by timing."""
    started = time.monotonic()
    if not config_is_safe(cfg):
        return _failed(started, "config", CONFIG)
    try:
        client = (factory or default_client)(cfg)
    except (OSError, imaplib.IMAP4.error, guard.GuardRefused) as exc:
        return _failed(started, "connect", _classify(exc))
    try:
        _open_readonly(client, cfg)
    except ImapFailure as failure:
        return _failed(started, failure.stage, failure.code)
    except (OSError, imaplib.IMAP4.error) as exc:
        return _failed(started, "session", _classify(exc))
    finally:
        _close(client)
    return ConnectionReport(True, "done", None, "Connected and the folder can be read.")
