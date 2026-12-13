"""Builds the FastAPI application.

The live API is still the Express server in ../server. This application is being built
alongside it and reaches parity stage by stage; it is not deployed anywhere yet.

Importing this module or calling create_app() opens no database connection. The engine is
created when the application starts (its lifespan) and disposed when it stops; even then the
pool connects only on first use.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import Settings, get_settings
from app.db.engine import Database, open_application_database


def create_app(settings: Settings | None = None, *, database: Database | None = None) -> FastAPI:
    """`database` is supplied by the protected test lifecycle; otherwise the app opens its own."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned = database is None
        app.state.database = open_application_database(settings) if database is None else database
        try:
            yield
        finally:
            # A database supplied from outside belongs to its owner, which disposes of it.
            if owned:
                app.state.database.dispose()

    # Interactive docs help during local development. Production exposes no extra routes,
    # matching the Express API, which has none.
    docs_enabled = not settings.is_production
    app = FastAPI(
        title="Against the Odds API",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
        lifespan=lifespan,
    )

    @app.get("/api/health")
    def health() -> dict[str, dict[str, str]]:
        # Reports only that this process is running. Database and football-provider checks
        # are added with the stages that introduce those endpoints (the Express health check
        # queries the database), so nothing here claims that either of them works.
        return {"data": {"status": "ok"}}

    return app


app = create_app()
