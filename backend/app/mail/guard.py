"""Outbound guard for the mail reader (same rules as `app.services.url_guard`).

`mail_imap_host` and `mail_imap_port` are user input, so without a guard the server could be
used to probe its internal network. Before any connection:

1. the host must be a syntactically valid host name or an IP literal;
2. the port must be in `MAIL_ALLOWED_PORTS` (default 993, TLS only);
3. every address the host resolves to must be public (not loopback, private, link-local,
   multicast, reserved, unspecified, CGNAT; IPv4-mapped IPv6 is judged by the embedded address)
   unless the host is listed in `ALLOWED_PRIVATE_HOSTS`;
4. the caller connects to the address that was checked (pinned), so a second DNS answer cannot
   redirect the connection; TLS still verifies the certificate against the host name.

A refusal carries no detail: callers report it like any failed connection.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass

from app.core.config import settings
from app.services.url_guard import _allowed_private_hosts, _is_unsafe_ip

_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?"
_HOSTNAME = re.compile(rf"^{_LABEL}(?:\.{_LABEL})*$")


class GuardRefused(Exception):
    """The destination is not allowed. The message is generic on purpose."""

    def __init__(self) -> None:
        super().__init__("connection destination refused")


@dataclass(frozen=True, slots=True)
class Destination:
    host: str  # as configured: used for TLS server name and certificate verification
    address: str  # the checked address to connect to
    port: int


def allowed_ports() -> frozenset[int]:
    return frozenset(
        int(p) for p in (x.strip() for x in settings.MAIL_ALLOWED_PORTS.split(",")) if p.isdigit()
    )


def host_is_valid(host: str) -> bool:
    """A host name (RFC 1123 labels, at most 253 characters) or an IP literal."""
    if not host or len(host) > 253:
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return bool(_HOSTNAME.match(host))
    return True


def port_is_allowed(port: int) -> bool:
    return port in allowed_ports()


def resolve_checked(host: str, port: int) -> Destination:
    """Resolve `host` and return the address to connect to; raises `GuardRefused`."""
    if not host_is_valid(host) or not port_is_allowed(port):
        raise GuardRefused
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise GuardRefused from exc
    addresses: list[str] = []
    for _family, _type, _proto, _canon, sockaddr in infos:
        address = str(sockaddr[0])
        try:
            ip = ipaddress.ip_address(address.split("%", 1)[0])
        except ValueError as exc:
            raise GuardRefused from exc
        if host.lower() not in _allowed_private_hosts() and _is_unsafe_ip(ip):
            raise GuardRefused  # one private answer refuses the host
        addresses.append(address)
    if not addresses:
        raise GuardRefused
    return Destination(host=host, address=addresses[0], port=port)
