"""Builds the FastAPI application.

The live API is still the Express server in ../server. This application is being built
alongside it and reaches parity stage by stage; it is not deployed anywhere yet.

Importing this module or calling create_app() opens no database connection and sends no
request: the resources are created when the application starts (app.api.lifespan), and even
then the database pool and the HTTP client connect only on first use.

Request path, outermost first (Starlette's own ServerErrorMiddleware wraps them all, and its
ExceptionMiddleware, with the handlers from app.api.errors, sits between them and the routes):

1. ResponseHeadersMiddleware: Helmet's security headers and CORS (preflight answered here)
2. ErrorGuardMiddleware: unexpected exceptions -> generic 500, one safe log line
3. JsonBodyMiddleware: express.json() before routing (400, 413, 415)
4. ExpressRoutingMiddleware: case-insensitive paths, optional trailing slash, HEAD as GET

Serve it with Uvicorn's server header, proxy headers and access log turned off (see the
README): the Server header identifies the software (Express sends none), X-Forwarded-For must
not be trusted until Stage 4B configures the proxy rule, and the access log would write every
request target with its query string (Express has no access log).
"""

import time

import httpx2
from fastapi import FastAPI

from app.api.auth import require_auth_for_mount
from app.api.body import JsonBodyMiddleware
from app.api.docs import OPENAPI_URL, add_documentation_routes
from app.api.errors import install_error_handlers
from app.api.lifespan import Clock, application_lifespan
from app.api.middleware import ErrorGuardMiddleware, ResponseHeadersMiddleware
from app.api.responses import JsonResponse
from app.api.routes import auth, matches, predictions, system
from app.api.routing import ExpressRoutingMiddleware, route_paths
from app.config import Settings, get_settings
from app.db.engine import Database
from app.football.rate_limiter import wall_clock_ms


def create_app(
    settings: Settings | None = None,
    *,
    database: Database | None = None,
    http_client: httpx2.Client | None = None,
    clock: Clock = wall_clock_ms,
    monotonic: Clock = time.monotonic,
) -> FastAPI:
    """`database` and `http_client` are supplied by tests (the protected test database, a mock
    transport); the application does not close what it is given. Otherwise it opens its own.
    `clock` is Date.now() in milliseconds; `monotonic` measures the uptime.
    """
    settings = settings or get_settings()
    app = FastAPI(
        title="Against the Odds API",
        # Only development serves the interactive docs and the schema; Express has neither.
        docs_url=None,
        redoc_url=None,
        openapi_url=OPENAPI_URL if settings.docs_enabled else None,
        # Express never redirects: /api/provider/ is served by the /api/provider route.
        redirect_slashes=False,
        default_response_class=JsonResponse,
        lifespan=application_lifespan(
            settings, database=database, http_client=http_client, clock=clock, monotonic=monotonic
        ),
    )
    install_error_handlers(app, before_not_found=require_auth_for_mount)
    routers = (system.router, auth.router, matches.router, predictions.router)
    for router in routers:
        app.include_router(router)
    if settings.docs_enabled:
        add_documentation_routes(app)

    # Each call wraps the middleware added before it: the last one added is the outermost.
    app.add_middleware(ExpressRoutingMiddleware, paths=route_paths(routers))
    app.add_middleware(JsonBodyMiddleware)
    app.add_middleware(ErrorGuardMiddleware)
    app.add_middleware(ResponseHeadersMiddleware, allowed_origins=settings.client_origins)
    return app


app = create_app()
