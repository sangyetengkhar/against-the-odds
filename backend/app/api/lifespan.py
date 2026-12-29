"""The application's resources and their lifecycle.

Created when the application starts (FastAPI's lifespan), in this order, and closed in reverse
order when it stops:

0. in production, the settings check (app.config.check_production_settings),
1. the token service (checks JWT_SECRET and JWT_EXPIRES_IN first, before anything is opened),
2. the database (one engine, from app.db.engine; creating it opens no connection),
3. the HTTP client for the football providers (one httpx2 client; it connects on first use),
4. the football service (no provider request and no database query at creation),
5. the historical football data (internal, no route uses it; no database query at creation),
6. the authentication service and the login rate limiter (in memory).

Startup therefore opens no database connection and sends no provider request. Resources passed
in by the caller (the protected test database, a client with a mock transport) belong to the
caller and are not closed here.

Cleanup: if startup fails partway, whatever was already created is closed before the error
propagates. Every cleanup step runs even if an earlier one fails; a failure is logged as one
safe line (the exception class only) and does not stop the others.

Routes receive the resources through the `get_resources` dependency, never from module globals,
so several applications (in tests) never share state.
"""

import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, ExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Annotated

import httpx2
from fastapi import Depends, FastAPI
from starlette.requests import Request

from app.api.errors import describe_error
from app.auth.rate_limit import FixedWindowRateLimiter
from app.auth.service import AuthService
from app.auth.tokens import TokenService
from app.config import ConfigurationError, Settings, check_production_settings
from app.db.engine import Database, open_application_database
from app.football.http import create_http_client
from app.football.rate_limiter import wall_clock_ms
from app.football.service import DatabaseMatchRepository, FootballService
from app.historical.service import HistoricalData

logger = logging.getLogger("app.api")

type Clock = Callable[[], float]


@dataclass(frozen=True)
class ApiResources:
    settings: Settings
    database: Database
    football: FootballService
    history: HistoricalData
    clock: Clock  # Date.now(): milliseconds since the epoch
    monotonic: Clock  # seconds, for the uptime
    started_at: float  # monotonic() when the application started
    tokens: TokenService
    auth: AuthService
    auth_limiter: FixedWindowRateLimiter


def _close_safely(name: str, close: Callable[[], None]) -> None:
    try:
        close()
    except Exception as error:
        logger.error("[api] closing the %s failed: %s", name, describe_error(error))


def open_resources(
    stack: ExitStack,
    settings: Settings,
    *,
    database: Database | None,
    http_client: httpx2.Client | None,
    clock: Clock,
    monotonic: Clock,
) -> ApiResources:
    """Creates what is missing; each resource created here is registered on `stack` for closing."""
    check_production_settings(settings)  # before anything is opened; does nothing outside production
    tokens = token_service(settings, clock)
    if database is None:
        database = open_application_database(settings)
        stack.callback(_close_safely, "database", database.dispose)
    if http_client is None:
        http_client = create_http_client()
        stack.callback(_close_safely, "HTTP client", http_client.close)
    football = FootballService(settings, DatabaseMatchRepository(database), client=http_client, clock=clock)
    stack.callback(_close_safely, "football service", football.close)
    auth = AuthService(database, tokens)
    limiter = FixedWindowRateLimiter(clock=clock)
    history = HistoricalData(database)
    return ApiResources(settings, database, football, history, clock, monotonic, monotonic(), tokens, auth, limiter)


def token_service(settings: Settings, clock: Clock) -> TokenService:
    if settings.jwt_secret is None:
        raise ConfigurationError("JWT_SECRET must be set (at least 32 bytes) to sign login tokens")
    try:
        return TokenService(settings.jwt_secret.get_secret_value(), settings.jwt_expires_in, clock=clock)
    except ValueError as error:  # its messages never contain the secret
        raise ConfigurationError(str(error)) from None


def application_lifespan(
    settings: Settings,
    *,
    database: Database | None = None,
    http_client: httpx2.Client | None = None,
    clock: Clock = wall_clock_ms,
    monotonic: Clock = time.monotonic,
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        with ExitStack() as stack:
            app.state.resources = open_resources(
                stack, settings, database=database, http_client=http_client, clock=clock, monotonic=monotonic
            )
            try:
                yield
            finally:
                del app.state.resources

    return lifespan


def get_resources(request: Request) -> ApiResources:
    resources: ApiResources = request.app.state.resources
    return resources


Resources = Annotated[ApiResources, Depends(get_resources)]
