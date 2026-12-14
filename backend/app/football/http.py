"""HTTP for the football providers: a port of server/src/services/providers/http.js.

Client lifecycle and threads: the football service owns one `httpx2.Client`, created once and
closed with the service. HTTPX2 documents that a Client "can be shared between threads"
(API reference, Client), and its connection pool is thread-safe; the client is never changed
after it is created, and every request passes its own headers. Like Node's fetch it keeps no
cookies, and it ignores proxy, certificate and .netrc settings from the environment
(trust_env=False), so nothing outside the application can add credentials or reroute requests.
Redirects are not followed, so the token header is never sent to another host.

Timeouts: Express aborts the whole request after 10 seconds (AbortSignal.timeout). HTTPX2 has
no overall deadline, only per-phase limits (connect, write, pool wait, each read), and no
documented way to cancel a synchronous request from another thread. So:

- each phase is limited to 10 seconds, so a request that stalls fails within 10 seconds of the
  stall, as in Express ("timed out");
- the response is streamed, and a 10-second deadline from the start of the request is checked
  when the headers arrive and after every body chunk. Headers after the deadline count as
  "timed out"; a body that is still arriving at the deadline is abandoned and reported as an
  unreadable response, which is also what Express reports when its abort interrupts the body.

This is not exact parity, and there is no guaranteed total request time. The deadline is
checked only between network reads, and each read may wait up to 10 seconds, so a server that
keeps sending a little data (for example its headers a few bytes at a time) can stretch one
request far beyond 10 seconds. No extra threads are started.
"""

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any, Final

import httpx2

from app.errors import AppError
from app.football.rate_limiter import RateLimiter
from app.js_compat import as_javascript_number, is_finite_number, number_from_string

REQUEST_TIMEOUT_SECONDS: Final = 10.0


def create_http_client(transport: httpx2.BaseTransport | None = None) -> httpx2.Client:
    """The provider client. Tests pass an httpx2.MockTransport; nothing else may."""
    return httpx2.Client(
        timeout=httpx2.Timeout(REQUEST_TIMEOUT_SECONDS),
        follow_redirects=False,
        trust_env=False,
        cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),  # stores no cookies
        transport=transport,
    )


@dataclass(frozen=True)
class ProviderResponse:
    """A finished response. `body` is None when it could not be read in time or at all."""

    status: int
    headers: httpx2.Headers
    body: bytes | None

    @property
    def ok(self) -> bool:
        return 200 <= self.status <= 299


def throttled_get(
    client: httpx2.Client,
    url: str,
    *,
    headers: Mapping[str, str],
    limiter: RateLimiter,
    provider_name: str,
    reserve: int = 0,
    monotonic: Callable[[], float] = time.monotonic,
) -> ProviderResponse:
    """Sends a throttled GET request.

    Raises AppError 429 if the local request budget is used up, or 503 if the provider cannot
    be reached or does not answer in time. The AppError is raised after the `except` block, so it
    neither chains nor keeps (as __context__) the HTTPX2 exception, which holds the request and
    with it the token header.
    """
    if not limiter.try_acquire(reserve=reserve):
        retry_after = limiter.retry_after_seconds()
        raise AppError(
            429,
            f"{provider_name} request limit reached ({limiter.snapshot()['limitPerMinute']} per minute). "
            f"Try again in about {retry_after} seconds",
            retry_after_seconds=retry_after,
        )

    deadline = monotonic() + REQUEST_TIMEOUT_SECONDS
    try:
        with client.stream("GET", url, headers=dict(headers)) as response:
            if monotonic() >= deadline:
                raise httpx2.ReadTimeout("the overall deadline passed before the headers arrived")
            body = _read_body(response, deadline, monotonic)
            return ProviderResponse(response.status_code, response.headers, body)
    except httpx2.TimeoutException:
        failure = "timed out"
    except httpx2.HTTPError, httpx2.InvalidURL:
        failure = "could not be reached"
    raise AppError(503, f"{provider_name} {failure}")


def _read_body(response: httpx2.Response, deadline: float, monotonic: Callable[[], float]) -> bytes | None:
    chunks: list[bytes] = []
    try:
        for chunk in response.iter_bytes():
            chunks.append(chunk)
            if monotonic() >= deadline:
                return None  # still arriving at the deadline: abandoned, as Express's abort does
    except httpx2.HTTPError, httpx2.StreamError:
        return None
    return b"".join(chunks)


def _refuse_constant(name: str) -> Any:
    raise ValueError(f"{name} is not valid JSON")  # JSON.parse refuses NaN and Infinity


def _javascript_number(text: str) -> int | float:
    # JSON.parse gives every number as a double: 2.0 is 2, and very large integers lose precision.
    return as_javascript_number(float(text))


def read_json(response: ProviderResponse, provider_name: str) -> Any:
    """Parses the body as response.json() does, turning anything unreadable into a 503."""
    unreadable = AppError(503, f"{provider_name} returned an unreadable response (HTTP {response.status})")
    if response.body is None:
        raise unreadable
    # fetch decodes UTF-8 with replacement characters and drops one leading byte order mark.
    text = response.body.decode("utf-8", errors="replace").removeprefix("\ufeff")
    try:
        return json.loads(
            text, parse_constant=_refuse_constant, parse_int=_javascript_number, parse_float=_javascript_number
        )
    except ValueError, RecursionError:  # RecursionError: nesting deeper than Python parses
        pass
    raise unreadable  # outside the except block: the parser's error (with body text) is not kept


def numeric_header(response: ProviderResponse, name: str) -> int | float | None:
    """A numeric response header, or None when it is missing, empty or not a finite number."""
    value = response.headers.get(name)
    if value is None or value == "":
        return None
    number = number_from_string(value)
    return as_javascript_number(number) if is_finite_number(number) else None
