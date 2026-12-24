"""A hard total time limit for each football provider request.

HTTPX2 only limits each phase of a request (connecting, each write, each read) and has no
documented way to cancel a synchronous request from another thread. A server that keeps sending
a few bytes at a time could therefore keep one request alive almost indefinitely.

The limit is enforced below HTTPX2 instead, in the network backend that its connection pool
(httpcore2) uses for every socket operation. `request_deadline(seconds)` sets a deadline for the
current thread (a context variable); while it is set, every operation on a provider connection
waits at most until that moment:

- the DNS lookup, run on a short-lived helper thread because the operating system's resolver
  cannot be given a timeout (if it is still running at the deadline it is abandoned and finishes
  on its own; nothing waits for it);
- each TCP connection attempt and the TLS handshake;
- every write and read, also on a kept-alive connection that a previous request opened.

Once the deadline has passed, the next operation fails at once with httpcore2's own timeout error,
which HTTPX2 turns into httpx2.ConnectTimeout, WriteTimeout or ReadTimeout as usual. So a request
never takes longer than its deadline, apart from the CPU time between two socket operations
(parsing a chunk), which is not waiting on the network.

The transport is HTTPX2's own HTTPTransport, with its connection pool rebuilt to use this backend
(the same settings and TLS context HTTPX2 would use). HTTPTransport keeps the pool in a private
attribute, and httpcore2 does not re-export its socket stream class; tests/test_bounded_requests.py
checks against real local servers that the backend is in use, so a dependency upgrade that changed
either would fail them.
"""

import socket
import ssl
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Final

import httpcore2
import httpx2
from httpcore2._backends.sync import SyncStream  # the plain socket stream; not re-exported by httpcore2

type Resolver = Callable[[str, int], Sequence[tuple[Any, ...]]]

_deadline: ContextVar[float | None] = ContextVar("football_request_deadline", default=None)

# Without a request deadline (nothing in the application sends one), phases keep HTTPX2's limits.
_POOL_LIMITS: Final = httpx2.Limits(max_connections=100, max_keepalive_connections=20, keepalive_expiry=5.0)


@contextmanager
def request_deadline(seconds: float) -> Iterator[float]:
    """Every provider socket operation in this block ends by `seconds` from now. Yields the deadline."""
    deadline = time.monotonic() + seconds
    token = _deadline.set(deadline)
    try:
        yield deadline
    finally:
        _deadline.reset(token)


def _remaining(timeout: float | None, error: type[Exception]) -> float | None:
    """The time this operation may wait: its own timeout, cut short by the request deadline."""
    deadline = _deadline.get()
    if deadline is None:
        return timeout
    left = deadline - time.monotonic()
    if left <= 0:
        raise error("the request deadline has passed")
    return left if timeout is None else min(timeout, left)


def system_resolver(host: str, port: int) -> Sequence[tuple[Any, ...]]:
    return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)


def _resolve(resolve: Resolver, host: str, port: int, timeout: float | None) -> Sequence[tuple[Any, ...]]:
    result: list[Sequence[tuple[Any, ...]]] = []
    failure: list[OSError] = []

    def lookup() -> None:
        try:
            result.append(resolve(host, port))
        except OSError as error:
            failure.append(error)

    worker = threading.Thread(target=lookup, name="football-dns", daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise httpcore2.ConnectTimeout("the name lookup did not finish before the deadline")
    if failure or not result or not result[0]:
        raise httpcore2.ConnectError("the name could not be resolved")
    return result[0]


class DeadlineStream(httpcore2.NetworkStream):
    """A connection whose every operation respects the current request deadline."""

    def __init__(self, stream: httpcore2.NetworkStream) -> None:
        self._stream = stream

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._stream.read(max_bytes, _remaining(timeout, httpcore2.ReadTimeout))

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._stream.write(buffer, _remaining(timeout, httpcore2.WriteTimeout))

    def close(self) -> None:
        self._stream.close()

    def start_tls(
        self, ssl_context: ssl.SSLContext, server_hostname: str | None = None, timeout: float | None = None
    ) -> httpcore2.NetworkStream:
        upgraded = self._stream.start_tls(ssl_context, server_hostname, _remaining(timeout, httpcore2.ConnectTimeout))
        return DeadlineStream(upgraded)

    def get_extra_info(self, info: str) -> Any:
        return self._stream.get_extra_info(info)


class DeadlineBackend(httpcore2.SyncBackend):
    """httpcore2's synchronous backend, with the DNS lookup and connection attempts bounded too."""

    def __init__(self, resolve: Resolver = system_resolver) -> None:
        self._resolve = resolve

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore2.NetworkStream:
        addresses = _resolve(self._resolve, host, port, _remaining(timeout, httpcore2.ConnectTimeout))
        source = None if local_address is None else (local_address, 0)
        last_error: OSError | None = None
        for _family, _type, _proto, _name, address in addresses:
            try:
                sock = socket.create_connection(
                    address[:2], _remaining(timeout, httpcore2.ConnectTimeout), source_address=source
                )
            except TimeoutError:
                raise httpcore2.ConnectTimeout("the connection did not open before the deadline") from None
            except OSError as error:
                last_error = error
                continue
            for option in socket_options or ():
                sock.setsockopt(*option)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return DeadlineStream(SyncStream(sock))
        raise httpcore2.ConnectError(type(last_error).__name__ if last_error else "no address to connect to")


class BoundedTransport(httpx2.HTTPTransport):
    """HTTPX2's transport with the same pool settings, using DeadlineBackend for every connection."""

    def __init__(self, *, verify: ssl.SSLContext | bool = True, resolve: Resolver = system_resolver) -> None:
        super().__init__(verify=verify, trust_env=False, limits=_POOL_LIMITS)
        ssl_context = httpx2.create_ssl_context(verify=verify, trust_env=False)
        self._pool.close()
        self._pool = httpcore2.ConnectionPool(
            ssl_context=ssl_context,
            max_connections=_POOL_LIMITS.max_connections,
            max_keepalive_connections=_POOL_LIMITS.max_keepalive_connections,
            keepalive_expiry=_POOL_LIMITS.keepalive_expiry,
            network_backend=DeadlineBackend(resolve),
        )

    @property
    def connection_pool(self) -> httpcore2.ConnectionPool:
        pool: httpcore2.ConnectionPool = self._pool
        return pool
