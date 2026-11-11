"""Sender authentication for fetched mail: configured sender plus the provider's DKIM verdict.

The `From:` header is written by the sender and proves nothing. A mail is trusted only when

1. it has exactly one `From:` header with exactly one address, and that address equals a
   configured sender (a full address, or a bare domain meaning any address of exactly that
   domain), and
2. the receiving provider's own `Authentication-Results` header reports `dkim=pass` for a
   signing domain aligned with the `From:` domain.

Only the topmost `Authentication-Results` header whose authserv-id is one the user trusts counts:
each hop prepends its header, so the provider's own is above any header the sender or an earlier
hop forged. Without a configured authserv-id nothing is trusted (fail closed).

Pure functions: no I/O, no logging.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from email.message import Message
from email.utils import getaddresses

# A sender setting ends up in a quoted IMAP search string. Only characters of plain ASCII
# addresses and domains are allowed: no quotes, backslashes, spaces or control characters.
_SENDER = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+$|^@?[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
_DKIM_DOMAIN = re.compile(r"header\.(?:d|i)=@?([A-Za-z0-9.\-]+)", re.IGNORECASE)
_AUTHSERV = re.compile(r"^[A-Za-z0-9.\-]+$")

# authserv-id per known IMAP host (the user may always set `mail_trusted_authserv` for any other provider)
KNOWN_AUTHSERV = {"imap.gmail.com": "mx.google.com", "imap.googlemail.com": "mx.google.com"}


def sender_is_safe(value: str) -> bool:
    """True for a plain ASCII address or bare domain that may be used in an IMAP search."""
    return len(value) <= 254 and bool(_SENDER.match(value))


def normalize_sender(value: str) -> str:
    """Lower case, without a leading `@` of a bare domain."""
    value = value.strip().lower()
    return value[1:] if value.startswith("@") else value


def default_authserv(imap_host: str) -> tuple[str, ...]:
    """The authserv-id to trust when the user did not set one: known for a few large providers, else none."""
    known = KNOWN_AUTHSERV.get(imap_host.strip().lower())
    return (known,) if known else ()


def parse_authserv(value: str) -> tuple[str, ...]:
    """Comma separated authserv-ids, lower case; invalid entries are dropped."""
    found = (part.strip().lower() for part in value.split(","))
    return tuple(part for part in found if part and _AUTHSERV.match(part))


def from_address(msg: Message) -> str | None:
    """The single `From:` address, lower case; None when the header is missing or ambiguous."""
    headers = msg.get_all("From") or []
    if len(headers) != 1:
        return None
    addresses = [addr for _, addr in getaddresses([str(headers[0])]) if addr]
    if len(addresses) != 1 or "@" not in addresses[0]:
        return None
    return addresses[0].strip().lower()


def sender_matches(msg: Message, senders: Iterable[str]) -> bool:
    """The real `From:` address equals a configured sender (IMAP FROM is only a substring search)."""
    address = from_address(msg)
    if address is None:
        return False
    for configured in senders:
        sender = normalize_sender(configured)
        if address == sender or ("@" not in sender and address.endswith("@" + sender)):
            return True
    return False


def _aligned(from_domain: str, signing: str) -> bool:
    """Relaxed DKIM alignment: same domain or one is a subdomain of the other. A signing domain
    without a dot (a bare top-level domain) is never aligned."""
    signing = signing.lower().strip(".")
    if "." not in signing:
        return False
    return (
        from_domain == signing or from_domain.endswith("." + signing) or signing.endswith("." + from_domain)
    )


def _authserv_id(header: str) -> str:
    """The authserv-id: the first token before the first `;` (a version number may follow it)."""
    head = header.split(";", 1)[0].split()
    return head[0].lower() if head else ""


def has_passing_dkim(msg: Message, trusted_authserv: Sequence[str]) -> bool:
    """True when the provider's topmost trusted `Authentication-Results` reports dkim=pass for a
    domain aligned with the `From:` address."""
    address = from_address(msg)
    if address is None or not trusted_authserv:
        return False
    from_domain = address.rsplit("@", 1)[1]
    trusted = {t.lower() for t in trusted_authserv}
    for raw in msg.get_all("Authentication-Results") or []:
        header = " ".join(str(raw).split())
        if _authserv_id(header) not in trusted:
            continue
        # Only the topmost trusted header is evaluated.
        for part in header.split(";")[1:]:
            part = part.strip()
            if not part.lower().startswith("dkim=pass") or part[9:10].isalnum():
                continue
            found = _DKIM_DOMAIN.search(part)
            if found and _aligned(from_domain, found.group(1)):
                return True
        return False
    return False


REJECT_SENDER = "sender"
REJECT_DKIM = "dkim"


def authentication_failure(
    msg: Message, senders: Iterable[str], trusted_authserv: Sequence[str]
) -> str | None:
    """None when the mail is authentic, else a fixed reason code (`sender` or `dkim`)."""
    if not sender_matches(msg, senders):
        return REJECT_SENDER
    if not has_passing_dkim(msg, trusted_authserv):
        return REJECT_DKIM
    return None
