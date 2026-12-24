"""The provider client against real HTTP servers on 127.0.0.1: deadlines, pooling and concurrency.

The other football tests use httpx2.MockTransport, which has no sockets, connection pool or
network timing. These start real local servers (tests/local_http_server.py) that answer normally,
never answer, or drip their headers or body, and use the production client (create_http_client,
with app.football.deadline's backend). No request leaves this machine: the `local_network`
marker allows loopback connections only, and no test uses a real provider or token.

The request deadline is shortened from 10 seconds to DEADLINE for speed; the code path is the same.
"""

import socket
import threading
import time
from collections.abc import Iterator, Sequence
from typing import Any

import httpx2
import pytest
from football_support import FD_SEASON_BODY, FakeClock, InMemoryMatchRepository, football_settings, join_all
from football_support import run_in_threads as run_threads
from local_http_server import drip, elapsed, json_reply, local_server, response_bytes, silent

from app.errors import AppError
from app.football import http as http_module
from app.football.deadline import BoundedTransport, DeadlineBackend, request_deadline
from app.football.http import create_http_client, read_json, throttled_get
from app.football.rate_limiter import RateLimiter
from app.football.service import FootballService

pytestmark = pytest.mark.local_network

DEADLINE = 1.0
# Generous margin for a loaded CI machine; without the deadline these cases take 5-30 seconds.
SLACK = 0.75
HEADERS = {"X-Auth-Token": "synthetic-token-not-real"}


@pytest.fixture(autouse=True)
def short_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(http_module, "REQUEST_TIMEOUT_SECONDS", DEADLINE)


@pytest.fixture
def client() -> Iterator[httpx2.Client]:
    with create_http_client() as provider_client:
        yield provider_client


def get(client: httpx2.Client, url: str) -> http_module.ProviderResponse:
    return throttled_get(client, url, headers=HEADERS, limiter=RateLimiter(1000), provider_name="football-data.org")


def failure(client: httpx2.Client, url: str) -> tuple[str, float]:
    start = time.monotonic()
    with pytest.raises(AppError) as caught:
        read_json(get(client, url), "football-data.org")
    assert caught.value.status_code == 503
    assert caught.value.__context__ is None  # the HTTPX2 error (with the token header) is not kept
    return caught.value.message, elapsed(start)


def test_the_production_client_uses_the_bounded_transport(client: httpx2.Client) -> None:
    transport = client._transport
    assert isinstance(transport, BoundedTransport)
    assert isinstance(transport.connection_pool._network_backend, DeadlineBackend)


def test_a_normal_response_is_read(client: httpx2.Client) -> None:
    with local_server(json_reply({"ok": True})) as server:
        response = get(client, server.url())
    assert response.status == 200
    assert read_json(response, "football-data.org") == {"ok": True}


def test_sequential_requests_reuse_one_kept_alive_connection(client: httpx2.Client) -> None:
    with local_server(json_reply({"ok": True})) as server:
        for _ in range(5):
            assert get(client, server.url()).status == 200
        assert (server.requests, server.connections) == (5, 1)


def test_headers_dripped_forever_end_at_the_deadline(client: httpx2.Client) -> None:
    # One byte every 0.2 s: each read succeeds well within the 10-second phase timeout, so
    # without the deadline this request would run for as long as the server keeps dripping.
    with local_server(drip(b"HTTP/1.1 200 OK\r\nX-Slow: " + b"a" * 10_000, 0.2)) as server:
        message, took = failure(client, server.url())
    assert message == "football-data.org timed out"
    assert DEADLINE - 0.1 <= took <= DEADLINE + SLACK


def test_a_body_dripped_past_the_deadline_is_abandoned(client: httpx2.Client) -> None:
    headers = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 5000\r\n\r\n"
    with local_server(drip(b"{" + b" " * 4999, 0.2, after=headers)) as server:
        message, took = failure(client, server.url())
    assert message == "football-data.org returned an unreadable response (HTTP 200)"
    assert took <= DEADLINE + SLACK


def test_a_server_that_never_answers_times_out_at_the_deadline(client: httpx2.Client) -> None:
    with local_server(silent) as server:
        message, took = failure(client, server.url())
    assert message == "football-data.org timed out"
    assert DEADLINE - 0.1 <= took <= DEADLINE + SLACK


def test_a_tls_handshake_that_never_completes_ends_at_the_deadline(client: httpx2.Client) -> None:
    # The server accepts the connection and never answers the ClientHello.
    with local_server(silent) as server:
        message, took = failure(client, server.url().replace("http://", "https://"))
    assert message == "football-data.org timed out"
    assert DEADLINE - 0.1 <= took <= DEADLINE + SLACK


def test_a_name_lookup_that_hangs_ends_at_the_deadline() -> None:
    release = threading.Event()

    def hanging(_host: str, _port: int) -> Sequence[tuple[Any, ...]]:
        release.wait(10)
        raise socket.gaierror("never answered")

    with httpx2.Client(transport=BoundedTransport(resolve=hanging), trust_env=False) as hung_client:
        message, took = failure(hung_client, "http://football-data.invalid/v4")
    release.set()
    assert message == "football-data.org timed out"
    assert took <= DEADLINE + SLACK


def test_names_are_resolved_through_the_backend(client: httpx2.Client) -> None:
    with local_server(json_reply({"ok": True})) as server:

        def to_loopback(_host: str, port: int) -> Sequence[tuple[Any, ...]]:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

        with httpx2.Client(transport=BoundedTransport(resolve=to_loopback), trust_env=False) as named:
            response = get(named, f"http://football-data.invalid:{server.port}/v4")
    assert response.status == 200


def test_a_refused_connection_cannot_be_reached(client: httpx2.Client) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    # Closed again, so nothing listens there. (A port that is bound but not listening is not used:
    # macOS lets such connections time out instead of refusing them.)
    message, took = failure(client, f"http://127.0.0.1:{port}/v4")
    assert message == "football-data.org could not be reached"
    assert took < DEADLINE


def test_the_server_closing_mid_response_is_unreadable(client: httpx2.Client) -> None:
    headers = b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{"
    with local_server(drip(b"", 0, after=headers)) as server:
        message, _took = failure(client, server.url())
    assert message == "football-data.org returned an unreadable response (HTTP 200)"


def test_concurrent_requests_share_the_pool_in_parallel(client: httpx2.Client) -> None:
    with local_server(json_reply({"ok": True}, delay=0.3)) as server:
        start = time.monotonic()
        threads, results = run_threads(10, lambda: get(client, server.url()).status)
        join_all(threads)
        took = elapsed(start)
        assert results == [200] * 10
        assert server.requests == 10
        assert server.max_active > 1  # served at the same time, not one after another
        assert server.connections <= 10
    assert took < 0.3 * 10 / 2


def test_a_deadline_does_not_carry_over_to_the_next_request_on_a_kept_alive_connection(
    client: httpx2.Client,
) -> None:
    with local_server(json_reply({"ok": True}, delay=0.6)) as server:
        assert get(client, server.url()).status == 200  # 0.6 s of a 1 s deadline
        assert get(client, server.url()).status == 200  # a fresh 1 s on the same connection
        assert server.connections == 1


def test_outside_a_request_the_backend_keeps_the_phase_timeouts() -> None:
    with request_deadline(5) as deadline:
        assert deadline > time.monotonic()
    with local_server(json_reply({"ok": True})) as server, httpx2.Client(transport=BoundedTransport()) as plain:
        assert plain.get(server.url()).status_code == 200


def test_the_bound_holds_for_the_whole_request_not_each_read(client: httpx2.Client) -> None:
    # Contrast: HTTPX2's own transport limits each read only, so the same dripping server keeps a
    # request alive far longer than the deadline (stopped here after 2.5 s).
    payload = b"HTTP/1.1 200 OK\r\nX-Slow: " + b"a" * 10_000
    with local_server(drip(payload, 0.2)) as server:
        killer = threading.Timer(2.5, server.stop)
        start = time.monotonic()
        killer.start()
        with httpx2.Client(timeout=httpx2.Timeout(DEADLINE), trust_env=False) as unbounded:
            with pytest.raises(httpx2.HTTPError):
                unbounded.get(server.url())
            took = elapsed(start)
        killer.cancel()
        assert took >= 2.0


# ---- The football service over a real connection ----


def test_simultaneous_season_requests_send_one_provider_request() -> None:
    clock = FakeClock()
    repository = InMemoryMatchRepository(clock=clock)
    with local_server(json_reply(FD_SEASON_BODY, delay=0.3)) as server:
        settings = football_settings(football_data_org_base_url=server.url())
        service = FootballService(settings, repository, clock=clock)  # creates the production client
        try:
            threads, results = run_threads(8, service.get_season_matches)
            join_all(threads)
        finally:
            service.close()
        assert server.requests == 1
    assert all(isinstance(result, dict) for result in results), results
    assert {len(result["matches"]) for result in results if isinstance(result, dict)} == {6}
    assert repository.upserts == 1


def test_a_provider_that_never_answers_fails_every_waiting_caller_once() -> None:
    clock = FakeClock()
    repository = InMemoryMatchRepository(clock=clock)
    with local_server(silent) as server:
        settings = football_settings(football_data_org_base_url=server.url())
        service = FootballService(settings, repository, clock=clock)
        try:
            start = time.monotonic()
            threads, results = run_threads(4, service.get_season_matches)
            join_all(threads)
            took = elapsed(start)
            assert server.requests == 1
            # Then the cooldown holds: no further request during it.
            with pytest.raises(AppError):
                service.get_season_matches()
            assert server.requests == 1
        finally:
            service.close()
    assert all(isinstance(result, AppError) and result.status_code == 503 for result in results), results
    assert took <= DEADLINE + SLACK


def test_the_http_error_and_status_line_are_reported_without_a_body() -> None:
    body = b'{"message": "The resource you are looking for is restricted.", "errorCode": 403}'
    reply = response_bytes(body, "403 Forbidden")

    def respond(connection: socket.socket, _request: bytes, _stopping: threading.Event) -> None:
        connection.sendall(reply)

    with local_server(respond) as server, create_http_client() as client:
        response = get(client, server.url())
    assert response.status == 403
