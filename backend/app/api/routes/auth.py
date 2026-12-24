"""/api/auth: registration, login, logout and the current user (server/src/routes/authRoutes.js).

Order of work per request, as in Express: the JSON body is parsed before routing
(app.api.body); registration and login then count against the rate limit, then validate their
input; logout and /me require a valid token.

Responses that carry a token are marked `Cache-Control: no-store` (Express sends no
Cache-Control header): nothing on the way may keep a copy of a login token.
"""

from fastapi import APIRouter, Depends
from starlette.requests import Request
from starlette.responses import Response

from app.api.auth import CurrentUserId, auth_rate_limit
from app.api.lifespan import Resources
from app.api.request_values import json_body
from app.api.responses import JsonResponse, data_response
from app.auth.validation import validate_login, validate_register

router = APIRouter(prefix="/api/auth")

NO_STORE = {"cache-control": "no-store"}


@router.post("/register", dependencies=[Depends(auth_rate_limit)], summary="Register")
def register(request: Request, resources: Resources) -> JsonResponse:
    data = validate_register(json_body(request))
    return data_response(resources.auth.register(data), status_code=201, headers=NO_STORE)


@router.post("/login", dependencies=[Depends(auth_rate_limit)], summary="Log in")
def login(request: Request, resources: Resources) -> JsonResponse:
    data = validate_login(json_body(request))
    return data_response(resources.auth.login(data), headers=NO_STORE)


@router.post("/logout", summary="Log out")
def logout(_user_id: CurrentUserId) -> Response:
    """Tokens are stateless: the client deletes its copy. This confirms the token was valid."""
    return Response(status_code=204)


@router.get("/me", summary="Current user")
def me(user_id: CurrentUserId, resources: Resources) -> JsonResponse:
    return data_response({"user": resources.auth.current_user(user_id)})
