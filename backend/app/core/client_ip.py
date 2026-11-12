"""Real client IP for rate limiting.

The API sits behind the Next.js proxy (and, in production, a Cloudflare
tunnel), so the direct TCP peer is always the proxy. Forwarded headers are
honoured only when TRUST_PROXY_HEADERS is enabled AND the direct peer is on a
private or loopback address (the docker network or localhost); otherwise the peer
address itself is used, so a caller cannot spoof its own bucket.
"""

import ipaddress

from starlette.requests import Request

from app.core.config import settings


def _parse(value: str):
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _is_internal(ip) -> bool:
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local


# An IPv6 subscriber usually owns a whole /64, so one address per guess is free for an attacker:
# counters and rate limits key on the /64 prefix (IPv4 as is, IPv4-mapped IPv6 as its IPv4 form).
IPV6_PREFIX_LENGTH = 64


def normalize_client(value: str) -> str:
    """Bucket identity of a client address: IPv4, or the IPv6 /64 prefix; other text unchanged."""
    ip = _parse(value)
    if ip is None:
        return value
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        network = ipaddress.ip_network(f"{ip}/{IPV6_PREFIX_LENGTH}", strict=False)
        return f"{network.network_address}/{IPV6_PREFIX_LENGTH}"
    return str(ip)


def get_client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    peer_ip = _parse(peer)
    if peer_ip is None or not _is_internal(peer_ip):
        return peer
    if not settings.TRUST_PROXY_HEADERS:
        return peer

    cf = _parse(request.headers.get("cf-connecting-ip", ""))
    if cf is not None:
        return str(cf)

    # X-Forwarded-For: walk from the right, skipping our own internal hops;
    # the first public address is the client as seen by the outermost proxy.
    xff = request.headers.get("x-forwarded-for", "")
    for part in reversed([p for p in xff.split(",") if p.strip()]):
        ip = _parse(part)
        if ip is None:
            break
        if not _is_internal(ip):
            return str(ip)
    return peer


def get_client_bucket(request: Request) -> str:
    """`get_client_ip` normalised for counters and rate limits (see `normalize_client`)."""
    return normalize_client(get_client_ip(request))
