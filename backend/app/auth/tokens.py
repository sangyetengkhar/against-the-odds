"""Login tokens: JWTs compatible with Express's middleware/auth.js (jsonwebtoken 9).

Express signs `{ sub: String(user.id) }` with HS256 and `expiresIn: JWT_EXPIRES_IN`, which gives
the payload `{"sub": "<id>", "iat": <now>, "exp": <now + lifetime>}` (in that order) and the
header `{"alg":"HS256","typ":"JWT"}`. PyJWT writes the same header and keeps the payload's key
order, so for the same secret and second a token made here is byte for byte the token Express
makes, and each backend accepts the other's tokens.

Verification is stricter than Express's, as approved for Stage 4B:

- only HS256 (jsonwebtoken also accepts HS384 and HS512 with a secret);
- `sub`, `iat` and `exp` are required; `sub` must be a string holding a positive whole number
  that fits a PostgreSQL integer (Express calls Number(sub) on any value, and an id such as
  "abc" then fails in SQL with a 500); `iat` may not be in the future (PyJWT's check).

A token that fails any check is simply invalid; the reason is never shown or logged.
"""

import math
import re
from collections.abc import Callable
from typing import Final

import jwt

ALGORITHM: Final = "HS256"
MIN_SECRET_BYTES: Final = 32  # PyJWT warns about shorter HMAC keys; RFC 7518 asks for 256 bits
MAX_USER_ID: Final = 2_147_483_647  # PostgreSQL integer (SERIAL)

# The `ms` package (2.1.3), which jsonwebtoken uses for string lifetimes. The number may be
# negative or fractional; the unit defaults to milliseconds; matching ignores letter case.
_DURATION: Final = re.compile(
    r"^(-?(?:\d+)?\.?\d+) *(milliseconds?|msecs?|ms|seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h|days?|d"
    r"|weeks?|w|years?|yrs?|y)?$",
    re.IGNORECASE | re.ASCII,  # JavaScript's \d is only 0-9
)
_SECOND: Final = 1000.0
_MINUTE: Final = _SECOND * 60
_HOUR: Final = _MINUTE * 60
_DAY: Final = _HOUR * 24
_UNIT_MS: Final = {
    "y": _DAY * 365.25,
    "w": _DAY * 7,
    "d": _DAY,
    "h": _HOUR,
    "m": _MINUTE,
    "s": _SECOND,
}
MAX_LIFETIME_MS: Final = 100 * _UNIT_MS["y"]  # 100 years as `ms` counts them (365.25 days each)
_DIGITS_ONLY: Final = re.compile(r"[1-9][0-9]*")


class InvalidTokenError(Exception):
    """The token is missing a claim, expired, altered or not ours. Carries no detail on purpose."""


def duration_ms(text: str) -> float | None:
    """ms(text) for a string: milliseconds, or None where `ms` returns undefined."""
    if len(text) > 100:
        return None
    match = _DURATION.match(text)
    if match is None or "\n" in text:  # JavaScript's $ does not match before a final newline
        return None
    value = float(match.group(1))
    unit = (match.group(2) or "ms").lower()
    if unit.startswith(("ms", "msec", "millisecond")):
        return value
    return value * _UNIT_MS[unit[0]]


def token_lifetime_seconds(expires_in: str) -> int:
    """The whole seconds a token lives (jsonwebtoken: floor(iat + ms / 1000) - iat).

    Raises ValueError for text `ms` cannot read (Express would fail at every login) and for
    lifetimes under one second or over 100 years (tokens expired on arrival, or effectively
    permanent). The message never repeats the value.
    """
    milliseconds = duration_ms(expires_in)
    if milliseconds is None:
        raise ValueError('JWT_EXPIRES_IN must be a duration such as "7d", "12h" or "90m"')
    if not 1000 <= milliseconds <= MAX_LIFETIME_MS:
        raise ValueError("JWT_EXPIRES_IN must be between one second and 100 years")
    return math.floor(milliseconds / 1000)


class TokenService:
    """Signs and verifies login tokens. `clock` returns milliseconds since the epoch."""

    def __init__(self, secret: str, expires_in: str, *, clock: Callable[[], float]) -> None:
        if len(secret.encode("utf-8")) < MIN_SECRET_BYTES:
            raise ValueError(f"JWT_SECRET must be at least {MIN_SECRET_BYTES} bytes long")
        token_lifetime_seconds(expires_in)
        self._secret = secret
        self._lifetime_ms = duration_ms(expires_in) or 0.0
        self._clock = clock

    def __repr__(self) -> str:
        return "TokenService(<secret hidden>)"

    def sign(self, user_id: int) -> str:
        issued_at = math.floor(self._clock() / 1000)
        expires_at = math.floor(issued_at + self._lifetime_ms / 1000)
        payload = {"sub": str(user_id), "iat": issued_at, "exp": expires_at}
        return jwt.encode(payload, self._secret, algorithm=ALGORITHM)

    def verify(self, token: str) -> int:
        """The user id in a valid token; InvalidTokenError otherwise.

        PyJWT checks the signature, the algorithm and that the claims exist. The times are
        checked here, against the injected clock, with jsonwebtoken's rules: expired once
        floor(now) >= exp, not yet valid while nbf > floor(now); and, PyJWT's stricter rule,
        an iat in the future is refused.
        """
        try:
            payload = jwt.decode(
                token,
                self._secret,
                algorithms=[ALGORITHM],
                options={
                    "require": ["sub", "iat", "exp"],
                    "verify_sub": True,
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                },
            )
        except jwt.PyJWTError:
            payload = None  # raised below, outside the except block: nothing is chained
        if payload is None or not self._times_are_valid(payload):
            raise InvalidTokenError
        subject = payload.get("sub")
        if not isinstance(subject, str) or not _DIGITS_ONLY.fullmatch(subject) or int(subject) > MAX_USER_ID:
            raise InvalidTokenError
        return int(subject)

    def _times_are_valid(self, payload: dict[str, object]) -> bool:
        now = self._clock() / 1000
        whole_now = math.floor(now)
        expires_at, issued_at = payload.get("exp"), payload.get("iat")
        if not _is_number(expires_at) or not _is_number(issued_at):
            return False
        if whole_now >= expires_at or issued_at > now:  # type: ignore[operator]
            return False
        if "nbf" in payload:
            not_before = payload["nbf"]
            if not _is_number(not_before) or not_before > whole_now:  # type: ignore[operator]
                return False
        return True


def _is_number(value: object) -> bool:
    """typeof value === 'number' for a JSON value (booleans are not numbers)."""
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
