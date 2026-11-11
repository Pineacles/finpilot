"""The user's mail settings as one validated object (settings keys: D.8 of the plan).

Keys: `mail_imap_host`, `mail_imap_port` (default 993), `mail_username`, `mail_password` (secret),
`mail_folder` (default INBOX), `mail_poll_minutes` (default 5, 0 = off), `mail_sender_overrides`
(JSON, per connector code), `mail_trusted_authserv` (default derived for known providers).

A connector reads mail only when a sender is configured for it: the connector's own default
`mail_senders` (empty for the bundled bank and card connectors, so nothing personal is baked in)
or the override. A user with no host, user name or password simply has no mail reader.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors import registry
from app.connectors.base import LiveConnector
from app.mail import dkim, guard
from app.mail.imap_client import ImapConfig, config_is_safe
from app.services.settings import get_setting

DEFAULT_PORT = 993
DEFAULT_FOLDER = "INBOX"
DEFAULT_POLL_MINUTES = 5
MAX_POLL_MINUTES = 24 * 60
MAILBOX_MAX = 128


class MailConfigError(ValueError):
    """The mail settings are present but unusable. The message is safe to show (no values)."""


@dataclass(frozen=True, slots=True)
class MailSettings:
    imap: ImapConfig
    poll_minutes: int
    authserv: tuple[str, ...]
    connectors: tuple[tuple[LiveConnector, tuple[str, ...]], ...]  # connector with its senders

    @property
    def senders(self) -> tuple[str, ...]:
        return tuple(s for _, senders in self.connectors for s in senders)


def mail_source(connector: LiveConnector) -> str | None:
    """The `LiveEvent.source` a connector uses for e-mail: the one ending in `_mail`."""
    return next((s for s in connector.sources if s.endswith("_mail")), None)


def parse_sender_overrides(raw: str) -> dict[str, tuple[str, ...]]:
    """`{"<connector code>": "sender, other.example"}` (a list of strings works too).

    Raises `MailConfigError` for invalid JSON, unknown connector codes or unsafe sender values.
    """
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise MailConfigError("mail_sender_overrides is not valid JSON") from exc
    if not isinstance(data, dict):
        raise MailConfigError("mail_sender_overrides must be a JSON object")
    known = {c.code for c in registry.LIVE_CONNECTORS if mail_source(c)}
    result: dict[str, tuple[str, ...]] = {}
    for code, value in data.items():
        if code not in known:
            raise MailConfigError("mail_sender_overrides names an unknown connector")
        parts = value.split(",") if isinstance(value, str) else value
        if not isinstance(parts, list) or not all(isinstance(p, str) for p in parts):
            raise MailConfigError("mail_sender_overrides values must be text or a list of text")
        senders = tuple(dkim.normalize_sender(p) for p in parts if p.strip())
        if any(not dkim.sender_is_safe(s) for s in senders):
            raise MailConfigError("a sender in mail_sender_overrides is not a plain address or domain")
        result[code] = senders
    return result


def _connector_senders(
    overrides: Mapping[str, tuple[str, ...]],
) -> list[tuple[LiveConnector, tuple[str, ...]]]:
    senders = {
        c.code: overrides.get(c.code, tuple(c.mail_senders))
        for c in registry.LIVE_CONNECTORS
        if mail_source(c)
    }
    active = {f"{code}.sender": ",".join(values) for code, values in senders.items() if values}
    enabled = registry.enabled_live_connectors(active)
    pairs = [(c, senders[c.code]) for c in enabled]
    flat = [s for _, values in pairs for s in values]
    if len(flat) != len(set(flat)):
        raise MailConfigError("a sender is assigned to more than one connector")
    return pairs


def validate_updates(values: Mapping[str, str]) -> None:
    """Check mail settings about to be saved; raises `MailConfigError` with a user-facing reason."""
    host = values.get("mail_imap_host", "").strip()
    if host and not guard.host_is_valid(host):
        raise MailConfigError("mail_imap_host is not a valid host name")
    if "mail_imap_port" in values and values["mail_imap_port"].strip():
        _port(values["mail_imap_port"])
    if "mail_poll_minutes" in values and values["mail_poll_minutes"].strip():
        _minutes(values["mail_poll_minutes"])
    if "mail_sender_overrides" in values:
        _connector_senders(parse_sender_overrides(values["mail_sender_overrides"]))
    if "mail_trusted_authserv" in values and values["mail_trusted_authserv"].strip():
        raw = values["mail_trusted_authserv"]
        if len(dkim.parse_authserv(raw)) != len([p for p in raw.split(",") if p.strip()]):
            raise MailConfigError("mail_trusted_authserv holds an invalid host name")
    if "mail_folder" in values and values["mail_folder"].strip():
        folder = values["mail_folder"]
        if '"' in folder or "\\" in folder or any(ord(c) < 32 for c in folder):
            raise MailConfigError("mail_folder contains characters that are not allowed")


def _port(raw: str) -> int:
    if not raw.strip().isdigit() or not 0 < int(raw) < 65536:
        raise MailConfigError("mail_imap_port must be a port number")
    if not guard.port_is_allowed(int(raw)):
        raise MailConfigError("mail_imap_port is not an allowed TLS port")
    return int(raw)


def _minutes(raw: str) -> int:
    if not raw.strip().isdigit() or int(raw) > MAX_POLL_MINUTES:
        raise MailConfigError("mail_poll_minutes must be a whole number of minutes (0 = off)")
    return int(raw)


def mailbox_key(username: str, host: str, folder: str) -> str:
    """`username@host/folder`; a hash when that does not fit the column."""
    key = f"{username}@{host}/{folder}"
    if len(key) <= MAILBOX_MAX:
        return key
    return "sha256:" + hashlib.sha256(key.encode()).hexdigest()


async def load(db: AsyncSession, user_id: str) -> MailSettings | None:
    """The user's mail settings; None when no host, user name, password or sender is set (reader off).

    Raises `MailConfigError` when they are set but invalid or leave no way to authenticate mail.
    """
    host = (await get_setting(db, user_id, "mail_imap_host")).strip()
    username = (await get_setting(db, user_id, "mail_username")).strip()
    password = await get_setting(db, user_id, "mail_password")
    if not (host and username and password):
        return None
    port_raw = (await get_setting(db, user_id, "mail_imap_port")).strip()
    minutes_raw = (await get_setting(db, user_id, "mail_poll_minutes")).strip()
    folder = (await get_setting(db, user_id, "mail_folder")).strip() or DEFAULT_FOLDER
    overrides = parse_sender_overrides(await get_setting(db, user_id, "mail_sender_overrides"))
    connectors = _connector_senders(overrides)
    if not connectors:
        return None  # no connector has a sender: nothing to read, and never an unfiltered search
    authserv = dkim.parse_authserv(await get_setting(db, user_id, "mail_trusted_authserv"))
    authserv = authserv or dkim.default_authserv(host)
    if not authserv:
        raise MailConfigError("mail_trusted_authserv is required for this provider")
    if not guard.host_is_valid(host):
        raise MailConfigError("mail_imap_host is not a valid host name")
    imap = ImapConfig(
        host=host,
        port=_port(port_raw) if port_raw else DEFAULT_PORT,
        username=username,
        password=password,
        folder=folder,
        senders=tuple(s for _, values in connectors for s in values),
    )
    if not config_is_safe(imap):
        raise MailConfigError("the mail settings contain characters that are not allowed")
    return MailSettings(
        imap=imap,
        poll_minutes=_minutes(minutes_raw) if minutes_raw else DEFAULT_POLL_MINUTES,
        authserv=authserv,
        connectors=tuple(connectors),
    )
