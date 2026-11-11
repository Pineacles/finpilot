"""Turn a fetched RFC 822 message into the `RawMessage` a live connector reads.

Safe by construction: only the stdlib `email` parser and `html.parser` run, nothing is fetched
(remote images, links and stylesheets are never opened), attachments are ignored, the number of
parts and the amount of text are capped, and an unknown charset falls back to a lossy decode
instead of failing. `text/plain` is preferred; HTML is reduced to text only when there is no plain
part. Never logs.
"""

from __future__ import annotations

import datetime as dt
import email
import email.errors
import hashlib
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

from app.connectors.base import RawMessage
from app.mail.dkim import from_address

MAX_PARTS = 64
MAX_TEXT_CHARS = 200_000
MAX_SUBJECT_CHARS = 500
MAX_FUTURE = dt.timedelta(days=1)

_BLOCK_TAGS = frozenset({"br", "p", "div", "tr", "li", "table", "h1", "h2", "h3", "h4", "h5", "h6"})
_CELL_TAGS = frozenset({"td", "th"})
_SKIP_TAGS = frozenset({"script", "style", "head", "title", "noscript"})


class MailParseError(ValueError):
    """The message could not be read at all (the reader rejects it as `unreadable`)."""


class _TextExtractor(HTMLParser):
    """HTML to text: drops script/style/head, turns block tags into line breaks, decodes entities."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in _CELL_TAGS:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    extractor = _TextExtractor()
    extractor.feed(html)
    extractor.close()
    return "".join(extractor.parts)


def _decode_payload(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    for charset in (part.get_content_charset(), "utf-8"):
        try:
            return payload.decode(charset or "utf-8")
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", errors="replace")


def _is_attachment(part: Message) -> bool:
    return "attachment" in str(part.get("Content-Disposition", "")).lower()


def _body_text(msg: Message) -> str:
    plain: str | None = None
    html: str | None = None
    for count, part in enumerate(msg.walk()):
        if count >= MAX_PARTS:
            break
        if part.is_multipart() or _is_attachment(part):
            continue
        kind = part.get_content_type()
        if kind == "text/plain" and plain is None:
            plain = _decode_payload(part)
        elif kind == "text/html" and html is None:
            html = _decode_payload(part)
        if plain is not None:
            break
    text = plain if plain is not None else html_to_text(html[: MAX_TEXT_CHARS * 4]) if html else ""
    return text[:MAX_TEXT_CHARS]


def _header(msg: Message, name: str) -> str:
    value = msg.get(name)
    if value is None:
        return ""
    try:
        return str(make_header(decode_header(str(value))))
    except (LookupError, UnicodeError, email.errors.HeaderParseError, ValueError):
        return str(value)


def _received_at(msg: Message, now: dt.datetime) -> dt.datetime:
    try:
        moment = parsedate_to_datetime(str(msg.get("Date", "")))
    except (TypeError, ValueError, IndexError):
        return now
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.UTC)
    return now if moment > now + MAX_FUTURE else moment.astimezone(dt.UTC)


def parse_message(raw: bytes, now: dt.datetime) -> tuple[Message, RawMessage]:
    """The parsed message (for header checks) and the `RawMessage` for the connector.

    A missing Message-ID is replaced by a hash of the bytes, so a re-scan finds the same id.
    The sender field carries the bare From address.
    """
    try:
        msg = email.message_from_bytes(raw)
        body = _body_text(msg)
        subject = _header(msg, "Subject")[:MAX_SUBJECT_CHARS]
    except (email.errors.MessageError, RecursionError, UnicodeError, LookupError, ValueError) as exc:
        raise MailParseError("unreadable message") from exc
    message_id = " ".join(str(msg.get("Message-ID", "")).split())
    if not message_id:
        message_id = "h:" + hashlib.sha256(raw).hexdigest()[:40]
    return msg, RawMessage(
        message_id=message_id,
        sender=from_address(msg) or "",
        subject=subject,
        body_text=body,
        received_at=_received_at(msg, now),
    )
