"""The client address the login rate limit counts, read safely from behind reverse proxies.

Every proxy appends the address it was connected from to X-Forwarded-For, and keeps whatever the
client sent before it. So only the entries the hosting's own proxies appended, the last ones, can
be trusted. On Render the application receives (measured on 24 December 2026 from two networks,
docs/post-release.md):

    connection peer:  Render-internal address
    X-Forwarded-For:  <anything the client sent>, <client>, <Cloudflare edge>, <Render-internal>

which makes the client the third address behind the peer: TRUSTED_PROXY_HOPS=3.

Counting hops alone (Express, proxy-addr) is not enough: if a request ever arrived through fewer
proxies, the same position would hold a value the client wrote itself. So the trusted part of the
chain must look as measured, and otherwise the connection's own address is counted. All such
requests then share one counter: stricter, never looser.
"""

import ipaddress
from typing import Final

from starlette.types import Scope

from app.api.request_values import node_header

type IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
type IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

# Private, loopback and link-local addresses. Written out because ipaddress's is_private also covers
# networks that no proxy uses (documentation ranges, for example).
_INTERNAL_NETWORKS: Final[tuple[IPNetwork, ...]] = tuple(
    ipaddress.ip_network(network)
    for network in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
)

# https://www.cloudflare.com/ips/ (read on 26 December 2026). They change very rarely. If Cloudflare
# adds a network that is missing here, its visitors share one counter until the list is updated.
_CLOUDFLARE_NETWORKS: Final[tuple[IPNetwork, ...]] = tuple(
    ipaddress.ip_network(network)
    for network in (
        "173.245.48.0/20",
        "103.21.244.0/22",
        "103.22.200.0/22",
        "103.31.4.0/22",
        "141.101.64.0/18",
        "108.162.192.0/18",
        "190.93.240.0/20",
        "188.114.96.0/20",
        "197.234.240.0/22",
        "198.41.128.0/17",
        "162.158.0.0/15",
        "104.16.0.0/13",
        "104.24.0.0/14",
        "172.64.0.0/13",
        "131.0.72.0/22",
        "2400:cb00::/32",
        "2606:4700::/32",
        "2803:f800::/32",
        "2405:b500::/32",
        "2405:8100::/32",
        "2a06:98c0::/29",
        "2c0f:f248::/32",
    )
)


def client_address(scope: Scope, trusted_proxy_hops: int) -> str:
    """The address to count this request under.

    0 hops (the default): the connection's own peer address; X-Forwarded-For is ignored.
    1 hop: the last X-Forwarded-For entry, which a single reverse proxy appended.
    2 or more: the entry that many places behind the peer, only if every address in between is
    internal and the outermost one is Cloudflare's edge.

    A missing, short, malformed or unexpected chain gives the peer address. The standard Forwarded
    header and the client-address headers (X-Real-IP, CF-Connecting-IP...) are never read.
    """
    client = scope.get("client")
    peer = str(client[0]) if client else ""
    if trusted_proxy_hops <= 0:
        return peer
    forwarded = node_header(scope, "x-forwarded-for")
    if forwarded is None:
        return peer
    chain = [peer, *(entry.strip(" \t") for entry in reversed(forwarded.split(",")))]
    if len(chain) <= trusted_proxy_hops or not _is_expected_route(chain[:trusted_proxy_hops]):
        return peer
    address = chain[trusted_proxy_hops]
    return address if _parse(address) is not None else peer


def _is_expected_route(proxies: list[str]) -> bool:
    """Whether the trusted addresses (nearest first) are the proxies in front of the application."""
    if len(proxies) == 1:
        return True  # a single reverse proxy: the peer itself, whatever its address
    *internal, edge = proxies
    return all(_is_in(address, _INTERNAL_NETWORKS) for address in internal) and _is_in(edge, _CLOUDFLARE_NETWORKS)


def _is_in(address: str, networks: tuple[IPNetwork, ...]) -> bool:
    ip = _parse(address)
    return ip is not None and any(ip in network for network in networks)


def _parse(address: str) -> IPAddress | None:
    """The IP address, or None for anything else (text, a port, a %zone)."""
    if "%" in address:
        return None
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip
