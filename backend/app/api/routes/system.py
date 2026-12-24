"""GET /, GET /api/health and GET /api/provider: ports of app.js and healthController.js.

Neither route synchronises football data or contacts a provider: the provider description
and status come from configuration and the service's in-memory state.
"""

from datetime import UTC, datetime

from fastapi import APIRouter

from app.api.lifespan import Resources
from app.api.responses import JsonResponse, data_response
from app.db.health import database_is_available
from app.js_compat import math_round, to_iso_string

router = APIRouter()


@router.get("/")
def root() -> JsonResponse:
    return data_response({"name": "Against the Odds API", "docs": "/api/health"})


@router.get("/api/health")
def health(resources: Resources) -> JsonResponse:
    """200 when the database answers SELECT 1, otherwise 503 with status "degraded".

    uptimeSeconds counts from the application's start (Express: process.uptime(), which also
    counts the few moments before the server starts).
    """
    healthy = database_is_available(resources.database)
    data = {
        "status": "ok" if healthy else "degraded",
        "database": "ok" if healthy else "unavailable",
        "football": resources.football.get_provider_status(),
        "uptimeSeconds": math_round(resources.monotonic() - resources.started_at),
        "timestamp": to_iso_string(datetime.fromtimestamp(resources.clock() / 1000, UTC)),
    }
    return data_response(data, status_code=200 if healthy else 503)


@router.get("/api/provider")
def provider(resources: Resources) -> JsonResponse:
    return data_response(resources.football.get_provider_info())
