"""/api/predictions: the logged-in user's predictions (server/src/routes/predictionRoutes.js).

Every route requires a valid token, checked before anything else: before the id in the path
and the body are validated, and (through app.api.auth.require_auth_for_mount, which main.py
runs before the not-found answer) before a path or method under /api/predictions that has no
route is answered with 404, exactly as Express's router.use(requireAuth) does. Responses are
marked `Cache-Control: private, no-cache` by the CurrentUserId dependency; their ETag can
answer a conditional request with 304 only after the route has run, so never without a token.
"""

from typing import Any

from fastapi import APIRouter
from starlette.requests import Request
from starlette.responses import Response

from app.api.auth import CurrentUserId
from app.api.lifespan import Resources
from app.api.request_values import json_body, query_value, route_id
from app.api.responses import JsonResponse
from app.predictions.service import PredictionService
from app.predictions.validation import validate_prediction

router = APIRouter(prefix="/api/predictions")


def _service(resources: Any) -> PredictionService:
    return PredictionService(
        resources.database, lock_started_matches=resources.settings.lock_started_matches, clock=resources.clock
    )


def _data(value: object, *, status_code: int = 200, headers: dict[str, str] | None = None) -> JsonResponse:
    # Express sends res.json({ data: undefined }) as {} when the prediction was deleted between
    # the change and the read that follows it; None stands for undefined here.
    body = {} if value is None else {"data": value}
    return JsonResponse(body, status_code=status_code, headers=headers)


@router.get("", summary="My predictions")
def list_predictions(request: Request, user_id: CurrentUserId, resources: Resources) -> JsonResponse:
    predictions = _service(resources).list(user_id, query_value(request.scope, "matchId"))
    return JsonResponse({"data": predictions})


@router.post("", summary="Create a prediction")
def create_prediction(request: Request, user_id: CurrentUserId, resources: Resources) -> JsonResponse:
    data = validate_prediction(json_body(request), require_match_id=True)
    new_id, created = _service(resources).create(user_id, data)
    return _data(created, status_code=201, headers={"location": f"/api/predictions/{new_id}"})


@router.put("/{prediction_id}", summary="Update a prediction")
def update_prediction(
    request: Request, prediction_id: str, user_id: CurrentUserId, resources: Resources
) -> JsonResponse:
    target = route_id(prediction_id)
    data = validate_prediction(json_body(request), require_match_id=False)
    return _data(_service(resources).update(user_id, target, data))


@router.delete("/{prediction_id}", summary="Delete a prediction")
def delete_prediction(prediction_id: str, user_id: CurrentUserId, resources: Resources) -> Response:
    _service(resources).delete(user_id, route_id(prediction_id))
    return Response(status_code=204)
