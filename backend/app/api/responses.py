"""JSON responses as Express writes them.

Express answers with `res.json()`, which gives every response:

- a compact JSON body, written as JSON.stringify writes it;
- `Content-Type: application/json; charset=utf-8`;
- a weak ETag computed from the body (Express's default `etag` setting), on errors too;
- a 304 Not Modified, instead of the body, for a GET or HEAD request whose If-None-Match
  matches the ETag, when the status is 2xx (the `fresh` check of `req.fresh`).

Bodies are `{ data, meta? }` for success and `{ error: { message, details? } }` for errors.

The conditional check runs when the response is sent, after the route has run, so it can never
skip authentication or authorization: a refused request is not 2xx and is never a 304. The API
sends no Cache-Control or Last-Modified headers (as Express), so the ETag only lets a client
revalidate its own copy. Shared caches do not store responses to requests that carry an
Authorization header (RFC 9111, section 3.5).
"""

import base64
import hashlib
import json
import math
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from app.api.request_values import node_header
from app.js_compat import JS_WHITESPACE, as_javascript_number, to_iso_string, truthy

JSON_MEDIA_TYPE: Final = "application/json; charset=utf-8"
GENERIC_ERROR_MESSAGE: Final = "Something went wrong on our side"

# fresh's CACHE_CONTROL_NO_CACHE_REGEXP: /(?:^|,)\s*?no-cache\s*?(?:,|$)/ (JavaScript's \s).
_NO_CACHE: Final = re.compile(f"(?:^|,)[{re.escape(JS_WHITESPACE)}]*?no-cache[{re.escape(JS_WHITESPACE)}]*?(?:,|$)")
# Removed from a 304, as Express does (res.send).
_NOT_MODIFIED_DROPPED: Final = frozenset({b"content-type", b"content-length", b"transfer-encoding"})


def javascript_json_value(value: object) -> object:
    """The value as JSON.stringify would see it, ready for json.dumps.

    Only the differences that occur in API data are handled: aware datetimes (repository
    timestamps) become Date#toJSON text, integral floats are written as integers (1.0 -> 1,
    -0.0 -> 0) and NaN or infinite floats become null. Strings, including PostgreSQL's own
    timestamp text inside nested JSON, are left exactly as they are. Anything json.dumps cannot
    write is an error, not a silent conversion.
    """
    if isinstance(value, dict):
        return {key: javascript_json_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [javascript_json_value(item) for item in value]
    if isinstance(value, datetime):
        return to_iso_string(value)
    if isinstance(value, float):
        return as_javascript_number(value) if math.isfinite(value) else None
    return value


def weak_etag(body: bytes) -> str:
    """Express's default ETag: W/"<length in hex>-<first 27 characters of the base64 SHA-1>"."""
    digest = base64.b64encode(hashlib.sha1(body).digest()).decode("ascii")[:27]  # noqa: S324 - not for security
    return f'W/"{len(body):x}-{digest}"'


def _token_list(value: str) -> list[str]:
    """fresh's parseTokenList: splits on commas and drops spaces around the tokens."""
    tokens: list[str] = []
    start = end = 0
    for index, character in enumerate(value):
        if character == " ":
            if start == end:
                start = end = index + 1
        elif character == ",":
            tokens.append(value[start:end])
            start = end = index + 1
        else:
            end = index + 1
    tokens.append(value[start:end])
    return tokens


def _matches(token: str, etag: str) -> bool:
    return token in (etag, f"W/{etag}") or f"W/{token}" == etag


def is_fresh(scope: Scope, status_code: int, etag: str) -> bool:
    """Express's req.fresh for a response with this ETag and no Last-Modified header."""
    if scope["method"] not in ("GET", "HEAD") or not (200 <= status_code < 300 or status_code == 304):
        return False
    none_match = node_header(scope, "if-none-match")
    modified_since = node_header(scope, "if-modified-since")
    if not truthy(none_match) and not truthy(modified_since):
        return False
    cache_control = node_header(scope, "cache-control")
    if cache_control and _NO_CACHE.search(cache_control):
        return False
    if none_match:  # If-None-Match takes precedence: If-Modified-Since is then ignored
        return none_match == "*" or any(_matches(token, etag) for token in _token_list(none_match))
    # Only If-Modified-Since: it can match only a Last-Modified header, which the API never sends.
    return False


class JsonResponse(Response):
    media_type = JSON_MEDIA_TYPE

    def __init__(self, content: object, status_code: int = 200, headers: Mapping[str, str] | None = None) -> None:
        super().__init__(content, status_code, headers)
        self.headers["etag"] = weak_etag(bytes(self.body))

    def render(self, content: object) -> bytes:
        text = json.dumps(javascript_json_value(content), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        return text.encode("utf-8")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        etag = self.headers["etag"]
        if not is_fresh(scope, self.status_code, etag):
            await super().__call__(scope, receive, send)
            return
        headers = [(name, value) for name, value in self.raw_headers if name not in _NOT_MODIFIED_DROPPED]
        await send({"type": "http.response.start", "status": 304, "headers": headers})
        await send({"type": "http.response.body", "body": b""})


def data_response(
    data: Any, *, meta: Any = None, status_code: int = 200, headers: Mapping[str, str] | None = None
) -> JsonResponse:
    """The success envelope: { data } or { data, meta }."""
    body: dict[str, Any] = {"data": data} if meta is None else {"data": data, "meta": meta}
    return JsonResponse(body, status_code=status_code, headers=headers)


def error_response(status_code: int, message: str, details: Any = None) -> JsonResponse:
    """The error envelope. Like Express, `details` is included only when it is truthy."""
    error: dict[str, Any] = {"message": message}
    if truthy(details):
        error["details"] = details
    return JsonResponse({"error": error}, status_code=status_code)
