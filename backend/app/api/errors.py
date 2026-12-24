"""Turning errors into API responses and safe log lines (a port of middleware/errorHandler.js).

Responses keep Express's messages and status codes:

- AppError: its own status and message, plus `details` when present;
- PostgreSQL 23505 (unique violation): 409 "That record already exists";
- 23503 (foreign key) and 23514 (check constraint): 400 "The request breaks a data rule";
- unknown routes and unsupported methods: 404 "Route not found: <METHOD> <path>";
- anything else: 500 "Something went wrong on our side".

Deliberate differences from Express, for safety:

- Express logs the whole error object for every 500 (with PostgreSQL's DETAIL line, which can
  repeat row values such as an email or a password hash) and adds the stack trace to responses
  in development. Here a failure is logged as one line: method, path (without the query
  string), the exception class, and for database errors only the SQLSTATE and the constraint
  name. Exception messages are never logged (only AppError messages, which are written to be
  shown), and responses never contain a stack trace.
- The not-found message leaves out the query string, which Express repeats.

Unexpected exceptions are handled by ErrorGuardMiddleware (app.api.middleware), not by an
exception handler: Starlette re-raises after running a handler registered for Exception, and
Uvicorn would then log the full traceback.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Final, cast

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import Scope

from app.api.responses import GENERIC_ERROR_MESSAGE, error_response
from app.errors import AppError

logger = logging.getLogger("app.api")

# Set by ExpressRoutingMiddleware when it answers a HEAD request with the GET route.
ORIGINAL_METHOD_KEY: Final = "ato.original_method"

DUPLICATE_MESSAGE: Final = "That record already exists"
DATA_RULE_MESSAGE: Final = "The request breaks a data rule"
INVALID_REQUEST_MESSAGE: Final = "The request is not valid"

# PostgreSQL SQLSTATE codes that Express answers with a client error.
_CONSTRAINT_RESPONSES: Final = {
    "23505": (409, DUPLICATE_MESSAGE),  # unique_violation
    "23503": (400, DATA_RULE_MESSAGE),  # foreign_key_violation
    "23514": (400, DATA_RULE_MESSAGE),  # check_violation
}


def request_method(scope: Scope) -> str:
    """The method the client sent (HEAD stays HEAD, although the GET route answers it)."""
    method: str = scope.get(ORIGINAL_METHOD_KEY, scope["method"])
    return method


def request_path(scope: Scope) -> str:
    """The path as the client sent it (still percent-encoded), without the query string."""
    raw_path = scope.get("raw_path")
    return raw_path.decode("latin-1") if raw_path else str(scope["path"])


def sqlstate_of(error: DBAPIError) -> str | None:
    sqlstate = getattr(error.orig, "sqlstate", None)
    return sqlstate if isinstance(sqlstate, str) else None


def constraint_of(error: DBAPIError) -> str | None:
    constraint = getattr(getattr(error.orig, "diag", None), "constraint_name", None)
    return constraint if isinstance(constraint, str) else None


def describe_error(error: BaseException) -> str:
    """What may be logged about an error. Never str(error) of anything but an AppError."""
    if isinstance(error, AppError):
        return f"AppError {error.status_code}: {error.message}"
    if isinstance(error, DBAPIError):
        driver = type(error.orig).__name__ if error.orig is not None else "unknown"
        return f"{type(error).__name__} ({driver}) sqlstate={sqlstate_of(error)} constraint={constraint_of(error)}"
    if isinstance(error, SQLAlchemyError):
        return type(error).__name__
    return type(error).__name__


def log_request_failure(scope: Scope, error: BaseException) -> None:
    logger.error("[api] %s %s failed: %s", request_method(scope), request_path(scope), describe_error(error))


def route_not_found(scope: Scope) -> Response:
    return error_response(404, f"Route not found: {request_method(scope)} {request_path(scope)}")


# Starlette calls each handler only for its own exception type (registered below).


async def _app_error(request: Request, exception: Exception) -> Response:
    error = cast(AppError, exception)
    if error.status_code >= 500:
        log_request_failure(request.scope, error)  # Express logs every error of 500 and above
    return error_response(error.status_code, error.message, error.details)


# Runs before the not-found answer; an AppError it raises is answered instead (see main.py).
NotFoundCheck = Callable[[Request], None]


def _http_error_handler(before_not_found: NotFoundCheck | None) -> Callable[[Request, Exception], Awaitable[Response]]:
    async def handle(request: Request, exception: Exception) -> Response:
        error = cast(HTTPException, exception)
        # Starlette raises 404 for an unknown path and 405 for a known path with another method;
        # Express answers both with its not-found handler.
        if error.status_code in (404, 405):
            if before_not_found is not None:
                try:
                    before_not_found(request)
                except AppError as refused:
                    return error_response(refused.status_code, refused.message, refused.details)
            return route_not_found(request.scope)
        return error_response(error.status_code, error.detail)

    return handle


async def _validation_error(_request: Request, _error: Exception) -> Response:
    # The routes parse their own input (Express semantics), so FastAPI's validation should never
    # run; if it does, its default 422 would repeat the input (a password, for example).
    return error_response(400, INVALID_REQUEST_MESSAGE)


async def _database_error(request: Request, exception: Exception) -> Response:
    error = cast(DBAPIError, exception)
    mapped = _CONSTRAINT_RESPONSES.get(sqlstate_of(error) or "")
    if mapped is not None:
        return error_response(*mapped)
    log_request_failure(request.scope, error)
    return error_response(500, GENERIC_ERROR_MESSAGE)


def install_error_handlers(app: FastAPI, *, before_not_found: NotFoundCheck | None = None) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(HTTPException, _http_error_handler(before_not_found))
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(DBAPIError, _database_error)
