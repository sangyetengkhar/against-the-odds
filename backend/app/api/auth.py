"""Authentication for routes: the reusable `CurrentUserId` dependency (Express's requireAuth)
and the login rate limit dependency.

`CurrentUserId` reads `Authorization: Bearer <token>` exactly as Express does (see
request_values.bearer_token): no usable token gives 401 "Please log in to continue", a token
that fails verification 401 "Your session has expired. Please log in again". Neither message
says why a token failed, and tokens and headers are never logged.

Once a request is authenticated, its response is marked `Cache-Control: private, no-cache`:
browsers may keep it but must revalidate it (the ETag), and shared caches must not store it.
A conditional request cannot skip authentication: the 304 decision is made only after the route
has run (app.api.responses), and the route runs only after this dependency.
"""

import re
from typing import Annotated, Final

from fastapi import Depends
from starlette.requests import Request

from app.api.client_address import client_address
from app.api.lifespan import Resources
from app.api.request_values import add_response_headers, bearer_token, node_header
from app.auth.rate_limit import TOO_MANY_ATTEMPTS_MESSAGE
from app.auth.tokens import InvalidTokenError
from app.errors import AppError

LOGIN_REQUIRED_MESSAGE: Final = "Please log in to continue"
SESSION_EXPIRED_MESSAGE: Final = "Your session has expired. Please log in again"
PRIVATE_RESPONSE: Final = ("cache-control", "private, no-cache")


def current_user_id(request: Request, resources: Resources) -> int:
    token = bearer_token(node_header(request.scope, "authorization"))
    if token is None:
        raise AppError(401, LOGIN_REQUIRED_MESSAGE)
    try:
        user_id: int | None = resources.tokens.verify(token)
    except InvalidTokenError:
        user_id = None  # raised below, outside the except block
    if user_id is None:
        raise AppError(401, SESSION_EXPIRED_MESSAGE)
    add_response_headers(request, [PRIVATE_RESPONSE])
    return user_id


CurrentUserId = Annotated[int, Depends(current_user_id)]

# Express mounts the predictions router with router.use(requireAuth), so authentication runs for
# every path under the mount (/api/predictions, /api/predictions/, /api/predictions/<anything>),
# any case, before the router looks for a route: a path or method without a route gives 401
# without a valid token and 404 only with one.
_PROTECTED_MOUNT: Final = re.compile(r"/api/predictions(?:/.*)?", re.IGNORECASE | re.DOTALL)


def require_auth_for_mount(request: Request) -> None:
    """Runs before a 404 is sent: authenticates requests under a protected mount (AppError 401)."""
    if _PROTECTED_MOUNT.fullmatch(request.scope["path"]):
        current_user_id(request, request.app.state.resources)


def auth_rate_limit(request: Request, resources: Resources) -> None:
    """Counts a registration or login attempt, before anything else checks the request."""
    limiter = resources.auth_limiter
    result = limiter.hit(client_address(request.scope, resources.settings.trusted_proxy_hops))
    add_response_headers(request, result.headers(limiter.window_ms))
    if result.exceeded:
        raise AppError(429, TOO_MANY_ATTEMPTS_MESSAGE)
