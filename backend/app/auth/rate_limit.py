"""The login and registration rate limit: a port of the express-rate-limit (8.x) limiter in
server/src/routes/authRoutes.js.

- One counter per client address, shared by POST /api/auth/register and /api/auth/login.
- 20 attempts per 15 minutes in a fixed window that starts at the client's first attempt
  (MemoryStore): the 21st attempt in the window is refused with 429 until the window ends.
- Counted before the endpoint validates anything; failed and successful attempts both count.
- IPv6 clients are grouped by /56 network (one household or customer usually gets a /56 or
  larger), IPv4-mapped IPv6 addresses count as their IPv4 address (ipKeyGenerator).
- Headers (IETF draft 7): `RateLimit-Policy: 20;w=900` and
  `RateLimit: limit=20, remaining=<n>, reset=<seconds>`, plus `Retry-After: <seconds>` on 429.

Express uses a limit of 1000 when NODE_ENV=test; this port has no test mode (tests construct
their own limiter). State lives in memory, per application: like Express's MemoryStore it is
per process, so several workers would each count separately (the API runs one).

Thread-safe (endpoints run in a thread pool) and bounded: expired clients are removed once per
window, as the MemoryStore's own timer does, so memory holds at most the clients seen in the
last two windows.
"""

import ipaddress
import math
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

AUTH_ATTEMPT_LIMIT: Final = 20
AUTH_WINDOW_MS: Final = 15 * 60 * 1000
IPV6_SUBNET: Final = 56
TOO_MANY_ATTEMPTS_MESSAGE: Final = "Too many attempts. Please wait a few minutes and try again"

_IPV4_COMPATIBLE: Final = ipaddress.IPv6Network("::/96")


def client_key(address: str) -> str:
    """ipKeyGenerator(address, 56): the key a client's attempts are counted under."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address  # not an IP address: counted as given (Express logs a warning and does the same)
    if isinstance(ip, ipaddress.IPv4Address):
        return str(ip)
    if ip.ipv4_mapped is not None:
        return str(ip.ipv4_mapped)
    # The deprecated IPv4-compatible notation (::1.2.3.4) counts as IPv4; ::1 and :: do not.
    if "." in address and ip in _IPV4_COMPATIBLE:
        return str(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return str(ipaddress.IPv6Network((int(ip), IPV6_SUBNET), strict=False))  # int(): drops a %zone


@dataclass(frozen=True)
class RateLimitResult:
    limit: int
    remaining: int
    reset_seconds: int
    exceeded: bool

    def headers(self, window_ms: int) -> list[tuple[str, str]]:
        policy = f"{self.limit};w={math.ceil(window_ms / 1000)}"
        status = f"limit={self.limit}, remaining={self.remaining}, reset={self.reset_seconds}"
        headers = [("ratelimit-policy", policy), ("ratelimit", status)]
        if self.exceeded:
            headers.append(("retry-after", str(self.reset_seconds)))
        return headers


class FixedWindowRateLimiter:
    def __init__(
        self,
        *,
        limit: int = AUTH_ATTEMPT_LIMIT,
        window_ms: int = AUTH_WINDOW_MS,
        clock: Callable[[], float],
    ) -> None:
        self.limit = limit
        self.window_ms = window_ms
        self._clock = clock
        self._lock = threading.Lock()
        self._clients: dict[str, list[float]] = {}  # key -> [hits, reset time in ms]
        self._next_sweep = clock() + window_ms

    def hit(self, address: str) -> RateLimitResult:
        """Counts one attempt from this client address."""
        key = client_key(address)
        with self._lock:
            now = self._clock()
            if now >= self._next_sweep:
                self._remove_expired(now)
            client = self._clients.get(key)
            if client is None or client[1] <= now:
                client = self._clients[key] = [0, now + self.window_ms]
            client[0] += 1
            hits, reset_at = int(client[0]), client[1]
        reset_seconds = max(0, math.ceil((reset_at - now) / 1000))
        return RateLimitResult(self.limit, max(self.limit - hits, 0), reset_seconds, hits > self.limit)

    def tracked_clients(self) -> int:
        with self._lock:
            return len(self._clients)

    def _remove_expired(self, now: float) -> None:
        self._clients = {key: client for key, client in self._clients.items() if client[1] > now}
        self._next_sweep = now + self.window_ms
