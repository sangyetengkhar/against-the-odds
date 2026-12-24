"""Application errors: a port of server/src/utils/AppError.js.

An AppError carries an HTTP status code and a safe, user-facing message. Stage 4's error
handler turns it into the API's `{ error: { message, details? } }` response; until then it is
only raised and returned inside the application.

Messages must never contain credentials, tokens, request headers, connection strings or
database row contents. Build them only from fixed text and values known to be safe.
"""

from typing import Any


class AppError(Exception):
    def __init__(
        self,
        status_code: int,
        message: str,
        details: Any = None,
        *,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.details = details  # optional, e.g. field-level validation errors
        # Set by the football provider for rate limits (Express: error.retryAfterSeconds).
        self.retry_after_seconds = retry_after_seconds

    def __repr__(self) -> str:
        return f"AppError({self.status_code}, {self.message!r})"


def service_unavailable(message: str) -> AppError:
    return AppError(503, message)
