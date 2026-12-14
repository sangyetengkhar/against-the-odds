"""Reading request values the way Express sees them.

Shared by the middleware and, from Stage 4B, by the routes. Nothing here validates a field of
a particular endpoint: that stays in each feature's own validation module.
"""

from typing import Final

from starlette.requests import Request
from starlette.types import Scope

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


def json_body(request: Request) -> object | None:
    """The parsed JSON body, or None when the request had none (Express: req.body undefined).

    Only `application/json` bodies are parsed (by JsonBodyMiddleware, before routing). JSON's
    own null can never be a body here: like Express, only an object or an array is accepted.
    """
    state = request.scope.get("state") or {}
    return state.get(JSON_BODY_KEY)
