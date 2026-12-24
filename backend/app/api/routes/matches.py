"""/api/matches: public match data and analysis (server/src/routes/matchRoutes.js).

No authentication. Ids are validated before anything else runs (validateIdParam), then the
season is loaded through the football service. Responses keep the ETag of every JSON response
and have no Cache-Control header, as in Express.
"""

from fastapi import APIRouter
from starlette.requests import Request

from app.api.lifespan import Resources
from app.api.request_values import query_value, route_id
from app.api.responses import JsonResponse, data_response
from app.matches import service

router = APIRouter(prefix="/api/matches")


@router.get("", summary="List matches")
def list_matches(request: Request, resources: Resources) -> JsonResponse:
    scope = request.scope
    matches, meta = service.list_matches(
        resources.football,
        status=query_value(scope, "status"),
        team=query_value(scope, "team"),
        round_=query_value(scope, "round"),
    )
    return data_response(matches, meta=meta)


@router.get("/{match_id}", summary="One match")
def get_match(match_id: str, resources: Resources) -> JsonResponse:
    match, meta = service.get_match(resources.football, resources.database, route_id(match_id))
    return data_response(match, meta=meta)


@router.get("/{match_id}/analysis", summary="Match analysis")
def get_match_analysis(match_id: str, resources: Resources) -> JsonResponse:
    data, meta = service.get_match_analysis(resources.football, resources.database, route_id(match_id))
    return data_response(data, meta=meta)
