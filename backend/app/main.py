"""Builds the FastAPI application.

The live API is still the Express server in ../server. This application is being built
alongside it and reaches parity stage by stage; it is not deployed anywhere yet.
"""

from fastapi import FastAPI

from app.config import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    # Interactive docs help during local development. Production exposes no extra routes,
    # matching the Express API, which has none.
    docs_enabled = not settings.is_production
    app = FastAPI(
        title="Against the Odds API",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    @app.get("/api/health")
    def health() -> dict[str, dict[str, str]]:
        # Reports only that this process is running. Database and football-provider checks
        # are added with the stages that introduce those connections, so nothing here
        # claims that either of them works.
        return {"data": {"status": "ok"}}

    return app


app = create_app()
