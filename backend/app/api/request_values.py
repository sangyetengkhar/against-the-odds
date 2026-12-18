"""Reading request values the way Express sees them.

Shared by the middleware and, from Stage 4B, by the routes. Nothing here validates a field of
a particular endpoint: that stays in each feature's own validation module.
"""

import urllib.parse
from typing import Final

from starlette.requests import Request
from starlette.types import Scope

from app.errors import AppError
from app.js_compat import is_integer, number_from_string

# Node.js (http.IncomingMessage) keeps only the first of these headers when a request repeats
# them; other repeated headers are joined with ", " (cookies with "; ").
_FIRST_VALUE_ONLY: Final = frozenset(
    {
        "age",
        "authorization",
        "content-length",
        "content-type",
        "etag",
        "expires",
        "from",
        "host",
        "if-modified-since",
        "if-unmodified-since",
        "last-modified",
        "location",
        "max-forwards",
        "proxy-authorization",
        "referer",
        "retry-after",
        "server",
        "user-agent",
    }
)

# Where JsonBodyMiddleware leaves the parsed body, in the request's state (scope["state"]).
JSON_BODY_KEY: Final = "json_body"
# Headers that dependencies ask to add to the response, whatever response it turns out to be
# (an error included): ResponseHeadersMiddleware adds them.
RESPONSE_HEADERS_KEY: Final = "response_headers"


def node_header(scope: Scope, name: str) -> str | None:
    """A request header as Express reads it (req.headers[name]): None when absent."""
    wanted = name.lower().encode("latin-1")
    values: list[str] = [value.decode("latin-1") for key, value in scope["headers"] if key.lower() == wanted]
    if not values:
        return None
    if name.lower() in _FIRST_VALUE_ONLY:
        return values[0]
    return ("; " if name.lower() == "cookie" else ", ").join(values)


def bearer_token(authorization: str | None) -> str | None:
    """The token of an `Authorization: Bearer <token>` header, read as Express's requireAuth does.

    Express splits the header on single spaces: the scheme must be exactly "Bearer" (case
    matters), the token is the second part (anything after a further space is ignored), and an
    empty token (two spaces) counts as no token. Verification belongs to Stage 4B.
    """
    parts = (authorization or "").split(" ")
    token = parts[1] if len(parts) > 1 else ""
    return token if parts[0] == "Bearer" and token else None


def add_response_headers(request: Request, headers: list[tuple[str, str]]) -> None:
    """Adds headers to this request's response, also when the route ends in an error.

    A header the response already has is not replaced.
    """
    request.scope.setdefault("state", {}).setdefault(RESPONSE_HEADERS_KEY, []).extend(headers)


def client_address(scope: Scope, trusted_proxy_hops: int) -> str:
    """The client's IP address, as Express's req.ip with app.set('trust proxy', hops).

    With 0 hops (the default) it is the connection's own peer address and X-Forwarded-For is
    ignored, so a client cannot choose the address it is counted under. With n hops, the
    connection and the last n-1 entries of X-Forwarded-For are trusted proxies: the address is
    the entry before them (proxy-addr), or the leftmost one if the header is shorter. The
    standard Forwarded header is never read (Express does not read it either).
    """
    client = scope.get("client")
    peer = str(client[0]) if client else ""
    if trusted_proxy_hops <= 0:
        return peer
    forwarded = node_header(scope, "x-forwarded-for")
    chain = [peer, *(entry.strip(" ") for entry in reversed(forwarded.split(",")))] if forwarded else [peer]
    return chain[min(trusted_proxy_hops, len(chain) - 1)]


# node:querystring's default limit (Express 5's "simple" query parser): later pairs are ignored.
_MAX_QUERY_KEYS: Final = 1000
MAX_ROUTE_ID: Final = 2_147_483_647  # PostgreSQL integer
INVALID_ROUTE_ID_MESSAGE: Final = "The id in the URL must be a positive whole number"


def _query_unescape(text: str) -> str:
    # querystring.unescape: "+" is a space; valid %XX escapes are decoded as UTF-8 bytes (invalid
    # sequences become U+FFFD); anything else is kept as written.
    return urllib.parse.unquote(text.replace("+", " "), errors="replace")


def query_value(scope: Scope, name: str) -> str | None:
    """String(req.query[name]) as Express 5 reads it, or None when the parameter is absent.

    Express 5 parses the query string with node:querystring: pairs split on "&" and on the first
    "=", "+" and %XX decoded, at most 1000 pairs, no bracket syntax. A repeated parameter is an
    array, which String() joins with commas ("a,b").
    """
    raw = scope.get("query_string", b"").decode("latin-1")
    values: list[str] = []
    for count, pair in enumerate(part for part in raw.split("&") if part):
        if count >= _MAX_QUERY_KEYS:
            break
        key, _equals, value = pair.partition("=")
        if _query_unescape(key) == name:
            values.append(_query_unescape(value))
    return ",".join(values) if values else None


def route_id(text: str) -> int:
    """validateIdParam: Number(text) must be a whole number from 1 to 2147483647, else 400.

    Number() semantics are kept ("1e3", " 7 " and "0x1f" are ids, as in Express); the value is
    checked before it is converted, so no out-of-range number ever reaches the database.
    """
    number = number_from_string(text)
    if not is_integer(number) or not 1 <= number <= MAX_ROUTE_ID:
        raise AppError(400, INVALID_ROUTE_ID_MESSAGE)
    return int(number)


def json_body(request: Request) -> object | None:
    """The parsed JSON body, or None when the request had none (Express: req.body undefined).

    Only `application/json` bodies are parsed (by JsonBodyMiddleware, before routing). JSON's
    own null can never be a body here: like Express, only an object or an array is accepted.
    """
    state = request.scope.get("state") or {}
    return state.get(JSON_BODY_KEY)
