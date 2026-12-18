"""Outer HTTP middleware: security headers, CORS, HEAD bodies and the last-resort error guard.

Plain ASGI classes rather than BaseHTTPMiddleware, so a response passes through unchanged
except for the headers added here, and exceptions are not wrapped in exception groups.

Order (outermost first; app.main adds them):

1. ResponseHeadersMiddleware: Helmet's headers and CORS on every response, also on errors from
   the inner layers, and the CORS preflight answer (as Express runs helmet() and cors() first).
2. ErrorGuardMiddleware: any exception from the inner middleware, the routes or the exception
   handlers becomes the generic 500, logged as one safe line and not re-raised.
3. JsonBodyMiddleware (app.api.body): express.json(), before routing.
4. ExpressRoutingMiddleware (app.api.routing): Express's path matching and HEAD.
"""

from collections.abc import Iterable
from typing import Final

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import log_request_failure
from app.api.request_values import RESPONSE_HEADERS_KEY, node_header
from app.api.responses import GENERIC_ERROR_MESSAGE, error_response
from app.test_database_guard import UnsafeTestDatabaseError

# helmet() 9 defaults, with Express's values (X-Powered-By is never sent here).
CONTENT_SECURITY_POLICY: Final = (
    "default-src 'self';base-uri 'self';font-src 'self' https: data:;form-action 'self';"
    "frame-ancestors 'self';img-src 'self' data:;object-src 'none';script-src 'self';"
    "script-src-attr 'none';style-src 'self' https: 'unsafe-inline';upgrade-insecure-requests"
)
SECURITY_HEADERS: Final = (
    ("content-security-policy", CONTENT_SECURITY_POLICY),
    ("cross-origin-opener-policy", "same-origin"),
    ("cross-origin-resource-policy", "same-origin"),
    ("origin-agent-cluster", "?1"),
    ("referrer-policy", "no-referrer"),
    ("strict-transport-security", "max-age=31536000; includeSubDomains"),
    ("x-content-type-options", "nosniff"),
    ("x-dns-prefetch-control", "off"),
    ("x-download-options", "noopen"),
    ("x-frame-options", "SAMEORIGIN"),
    ("x-permitted-cross-domain-policies", "none"),
    ("x-xss-protection", "0"),
)
CORS_ALLOWED_METHODS: Final = "GET,POST,PUT,DELETE"
CORS_ALLOWED_HEADERS: Final = "Content-Type,Authorization"

_ENCODED_SECURITY_HEADERS: Final = tuple((name.encode(), value.encode()) for name, value in SECURITY_HEADERS)


def _with_header(headers: list[tuple[bytes, bytes]], name: bytes, value: bytes) -> None:
    """Adds a header, or for Vary adds the value to an existing one (as the vary package does)."""
    if name == b"vary":
        for index, (existing, current) in enumerate(headers):
            if existing.lower() == b"vary":
                headers[index] = (existing, current + b", " + value)
                return
    headers.append((name, value))


class ResponseHeadersMiddleware:
    """helmet() and cors() as configured in server/src/app.js.

    CORS: a request without an Origin header or from an allowed origin gets `Vary: Origin` and,
    when it sent an Origin, `Access-Control-Allow-Origin` with that origin. Such an OPTIONS
    request is answered at once with 204 (any path, as the cors package does). A disallowed
    origin gets no CORS headers at all; its request still runs, and the browser refuses the
    response. Its OPTIONS request reaches the routes, which answer 404 (Express answers 200
    with an Allow header on known paths: a documented difference with the same result for the
    browser).

    A HEAD response keeps its headers (Content-Length and ETag of the GET body) without the body.
    """

    def __init__(self, app: ASGIApp, *, allowed_origins: Iterable[str]) -> None:
        self.app = app
        self.allowed_origins = frozenset(allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # One state dict for the whole request: inner layers that copy the scope share it.
        state = scope.setdefault("state", {})
        origin = node_header(scope, "origin")
        allowed = not origin or origin in self.allowed_origins
        cors: list[tuple[bytes, bytes]] = []
        if allowed:
            if origin:
                cors.append((b"access-control-allow-origin", origin.encode("latin-1")))
            cors.append((b"vary", b"Origin"))
        if allowed and scope["method"] == "OPTIONS":
            await self._preflight(cors, send)
            return
        is_head = scope["method"] == "HEAD"

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _value in headers}
                # A route may set its own Content-Security-Policy (only the development docs do).
                headers.extend(header for header in _ENCODED_SECURITY_HEADERS if header[0] not in present)
                for name, value in state.get(RESPONSE_HEADERS_KEY, ()):
                    encoded = name.lower().encode("latin-1")
                    if encoded not in present:
                        headers.append((encoded, value.encode("latin-1")))
                        present.add(encoded)
                for name, value in cors:
                    _with_header(headers, name, value)
                message = {**message, "headers": headers}
            elif message["type"] == "http.response.body" and is_head:
                message = {**message, "body": b""}
            await send(message)

        await self.app(scope, receive, send_with_headers)

    @staticmethod
    async def _preflight(cors: list[tuple[bytes, bytes]], send: Send) -> None:
        headers = [
            *_ENCODED_SECURITY_HEADERS,
            *cors,
            (b"access-control-allow-methods", CORS_ALLOWED_METHODS.encode()),
            (b"access-control-allow-headers", CORS_ALLOWED_HEADERS.encode()),
            (b"content-length", b"0"),
        ]
        await send({"type": "http.response.start", "status": 204, "headers": headers})
        await send({"type": "http.response.body", "body": b""})


class ErrorGuardMiddleware:
    """The last word on unexpected exceptions: a generic 500, one safe log line, no re-raise.

    Starlette's ServerErrorMiddleware (outside every user middleware) re-raises whatever reaches
    it, and Uvicorn then logs the traceback with the exception's text and its chained causes:
    for a database error that includes PostgreSQL's DETAIL line. Nothing may reach it.

    Only Exception is caught: cancellation, KeyboardInterrupt and SystemExit pass through, so
    shutdown is never delayed or hidden. A test database safety failure is answered with the
    500 and then re-raised, so a test run can never miss it (its messages contain no secrets).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        response_started = False

        async def tracking_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as error:
            log_request_failure(scope, error)
            if not response_started:
                await error_response(500, GENERIC_ERROR_MESSAGE)(scope, receive, send)
            if isinstance(error, UnsafeTestDatabaseError):
                raise
