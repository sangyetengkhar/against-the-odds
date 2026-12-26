"""Which address the login rate limit counts, for every kind of X-Forwarded-For chain.

The rule under test: a client can never choose the counted address. The result is either the address
the hosting's proxies reported or, when the chain is not the measured one, the connection's peer.
"""

import itertools
from typing import Any

import pytest
from api_support import api_settings, build_app, raw_request
from fastapi.testclient import TestClient

from app.api.client_address import client_address

PEER = "10.20.0.1"  # Render-internal
INTERNAL = "10.30.0.2"  # Render-internal, appended last
EDGE = "172.68.10.20"  # Cloudflare
CLIENT = "203.0.113.50"
ATTACKER = "198.51.100.66"
SPOOF = "192.0.2.99"
HOPS = 3  # production


def scope(peer: str | None, *forwarded: str) -> dict[str, Any]:
    headers = [(b"x-forwarded-for", value.encode()) for value in forwarded]
    return {"client": (peer, 5000) if peer else None, "headers": headers}


def counted(*forwarded: str, peer: str = PEER, hops: int = HOPS) -> str:
    return client_address(scope(peer, *forwarded), hops)


# ---- The measured chain ----


def test_the_measured_chain_counts_the_client() -> None:
    assert counted(f"{CLIENT}, {EDGE}, {INTERNAL}") == CLIENT
    assert counted(f"{CLIENT},{EDGE},{INTERNAL}") == CLIENT
    assert counted(CLIENT, EDGE, INTERNAL) == CLIENT  # separate header lines are one list


@pytest.mark.parametrize(
    "sent",
    [
        SPOOF,
        f"{SPOOF}, 192.0.2.98",
        f"{SPOOF}, {EDGE}, {INTERNAL}",  # a copy of the expected chain
        f"{SPOOF}, {EDGE}, {INTERNAL}, {PEER}",
        ", ".join([SPOOF] * 200),
        "garbage, , unknown",
        ",,,",
        "",
        f"{SPOOF}:443, [2001:db8::1]:443, fe80::1%eth0",
        "2001:db8::1",
        "\u00e9\u00ff",
    ],
)
def test_whatever_the_client_sends_stays_behind_its_real_address(sent: str) -> None:
    assert counted(f"{sent}, {CLIENT}, {EDGE}, {INTERNAL}") == CLIENT
    assert counted(sent, f"{CLIENT}, {EDGE}, {INTERNAL}") == CLIENT


@pytest.mark.parametrize("client", ["2001:db8:1:2::3", "2001:DB8::1", "::ffff:203.0.113.50", "2606:4700::1111"])
def test_ipv6_clients_are_counted(client: str) -> None:
    assert counted(f"{SPOOF}, {client}, {EDGE}, {INTERNAL}") == client


def test_the_proxies_may_use_ipv6_too() -> None:
    assert counted(f"{CLIENT}, 2606:4700:10::1, fd00::2", peer="fd00::1") == CLIENT
    assert counted(f"{CLIENT}, ::ffff:{EDGE}, ::ffff:{INTERNAL}", peer=f"::ffff:{PEER}") == CLIENT


# ---- Anything else counts the connection ----


def test_a_missing_header_counts_the_connection() -> None:
    assert counted() == PEER
    assert client_address({"client": (PEER, 1), "headers": [(b"forwarded", b"for=192.0.2.99")]}, HOPS) == PEER
    for name in (b"x-real-ip", b"true-client-ip", b"cf-connecting-ip"):
        assert client_address({"client": (PEER, 1), "headers": [(name, SPOOF.encode())]}, HOPS) == PEER


@pytest.mark.parametrize(
    "forwarded",
    [
        "",
        SPOOF,  # nothing appended
        f"{SPOOF}, {INTERNAL}",
        f"{EDGE}, {INTERNAL}",  # the client entry is missing
        f"{SPOOF}, {ATTACKER}, {INTERNAL}",  # Cloudflare bypassed: the spoof is third
        f"{SPOOF}, {EDGE}, {INTERNAL}, {ATTACKER}, {INTERNAL}",  # the same, with a copied chain
        f"{SPOOF}, {CLIENT}, {EDGE}",  # the internal hop is missing
        f"{SPOOF}, {CLIENT}, {EDGE}, {INTERNAL}, {INTERNAL}",  # one internal hop more
        f"{CLIENT}, {INTERNAL}, {EDGE}",  # the wrong order
        f"{CLIENT}, 203.0.113.7, {INTERNAL}",  # a documentation address is not a proxy
    ],
)
def test_an_unexpected_chain_counts_the_connection(forwarded: str) -> None:
    assert counted(forwarded) == PEER


def test_a_public_peer_is_not_renders_proxy() -> None:
    assert counted(f"{SPOOF}, {EDGE}, {INTERNAL}", peer=ATTACKER) == ATTACKER
    assert client_address(scope(None, f"{SPOOF}, {EDGE}, {INTERNAL}"), HOPS) == ""


@pytest.mark.parametrize("bad", ["", "unknown", "_hidden", "203.0.113.50:443", "[2001:db8::1]", "fe80::1%x", "1.2.3"])
def test_a_malformed_entry_in_the_trusted_part_counts_the_connection(bad: str) -> None:
    assert counted(f"{SPOOF}, {bad}, {EDGE}, {INTERNAL}") == PEER
    assert counted(f"{SPOOF}, {CLIENT}, {bad}, {INTERNAL}") == PEER
    assert counted(f"{SPOOF}, {CLIENT}, {EDGE}, {bad}") == PEER


def test_a_client_on_cloudflares_network_is_counted_by_the_address_cloudflare_reports() -> None:
    assert counted(f"{SPOOF}, 104.28.0.1, {EDGE}, {INTERNAL}") == "104.28.0.1"


def test_no_route_lets_the_client_choose_the_counted_address() -> None:
    """Every route of up to five appended addresses, with client-sent prefixes that imitate proxies."""
    fake_edge, fake_internal = "104.16.0.99", "10.99.0.99"
    prefixes = [
        [],
        [SPOOF],
        [SPOOF, fake_edge],
        [SPOOF, fake_internal],
        [SPOOF, fake_edge, fake_internal],
        [SPOOF, fake_edge, fake_internal, fake_internal],
        [SPOOF] * 4,
    ]
    for length in range(5):
        for route in itertools.product([EDGE, INTERNAL, CLIENT], repeat=length):
            for sent in prefixes:
                chain = ", ".join([*sent, ATTACKER, *route])  # ATTACKER: where the client connected from
                result = counted(chain)
                assert result not in sent, chain
                assert result in {PEER, ATTACKER, *route}, chain
                assert (result == ATTACKER) == (route == (EDGE, INTERNAL)), chain


# ---- Other settings ----


def test_forwarded_headers_are_ignored_by_default() -> None:
    assert counted(f"{CLIENT}, {EDGE}, {INTERNAL}", hops=0) == PEER
    assert client_address(scope(None), 0) == ""


def test_one_trusted_hop_takes_the_address_its_proxy_added() -> None:
    assert counted(f"{SPOOF}, {CLIENT}", hops=1) == CLIENT
    assert counted(SPOOF, CLIENT, hops=1) == CLIENT
    assert counted(hops=1) == PEER
    assert counted("not an address", hops=1) == PEER


def test_other_hop_counts_never_return_a_client_sent_value_on_renders_chain() -> None:
    chain = f"{SPOOF}, {CLIENT}, {EDGE}, {INTERNAL}"
    assert {hops: counted(chain, hops=hops) for hops in range(6)} == {
        0: PEER,
        1: INTERNAL,
        2: PEER,
        3: CLIENT,
        4: PEER,
        5: PEER,
    }


# ---- Through the API, as in production ----


def test_the_login_limit_is_per_client_and_cannot_be_reset_by_spoofing() -> None:
    harness = build_app(api_settings(trusted_proxy_hops=HOPS))
    with TestClient(harness.app) as client:

        def attempt(forwarded: str | None) -> tuple[int, str | None]:
            headers = [("Content-Type", "application/json")]
            if forwarded is not None:
                headers.append(("X-Forwarded-For", forwarded))
            body = b'{"email":"","password":""}'
            response = raw_request(client, "POST", "/api/auth/login", headers, body, peer=(PEER, 1))
            return response.status, response.header("ratelimit")

        for number in range(20):
            spoofed = f"192.0.2.{number}, {CLIENT}, {EDGE}, {INTERNAL}"
            assert attempt(spoofed) == (400, f"limit=20, remaining={19 - number}, reset=900")
        assert attempt(f"{SPOOF}, {CLIENT}, {EDGE}, {INTERNAL}")[0] == 429

        # Another client, over IPv4 and IPv6, still has all its attempts.
        assert attempt(f"{ATTACKER}, {EDGE}, {INTERNAL}") == (400, "limit=20, remaining=19, reset=900")
        assert attempt(f"2001:db8:1:100::1, {EDGE}, {INTERNAL}") == (400, "limit=20, remaining=19, reset=900")
        assert attempt(f"2001:db8:1:1ff::2, {EDGE}, {INTERNAL}") == (400, "limit=20, remaining=18, reset=900")

        # Unexpected chains share the connection's counter, whatever they claim.
        for number, chain in enumerate([None, SPOOF, "garbage", f"192.0.2.1, {ATTACKER}, {INTERNAL}"]):
            assert attempt(chain) == (400, f"limit=20, remaining={19 - number}, reset=900")
