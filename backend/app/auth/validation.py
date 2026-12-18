"""Registration and login input: a port of validateRegister and validateLogin in
server/src/middleware/validate.js, with the same messages and normalisation.

JavaScript semantics kept: lengths are UTF-16 code units (String#length), trim() removes
JavaScript's whitespace, the email pattern matches UTF-16 code units (no `u` flag) and its `\\s`
is JavaScript's, and `\\d` means only the ASCII digits. A field that is missing or not a string
counts as empty, as does every field of a body that is not a JSON object.
"""

import re
from dataclasses import dataclass
from typing import Final

from app.errors import AppError
from app.js_compat import JS_WHITESPACE, as_utf16_units, trim, utf16_length

INVALID_FIELDS_MESSAGE: Final = "Please fix the highlighted fields"

_NOT_SPACE_OR_AT: Final = f"[^{re.escape(JS_WHITESPACE)}@]"
_EMAIL_PATTERN: Final = re.compile(rf"{_NOT_SPACE_OR_AT}+@{_NOT_SPACE_OR_AT}+\.{_NOT_SPACE_OR_AT}{{2,}}")
_LETTER: Final = re.compile(r"[A-Za-z]")
_DIGIT: Final = re.compile(r"[0-9]")


@dataclass(frozen=True)
class RegisterInput:
    name: str
    email: str
    password: str


@dataclass(frozen=True)
class LoginInput:
    email: str
    password: str


def _text(body: object, field: str) -> str | None:
    value = body.get(field) if isinstance(body, dict) else None
    return value if isinstance(value, str) else None


def _email(body: object) -> str:
    # JavaScript's toLowerCase and Python's lower agree on letters (final sigma included); they
    # can differ only where the two Unicode versions do.
    return trim(_text(body, "email") or "").lower()


def validate_register(body: object) -> RegisterInput:
    errors: dict[str, str] = {}
    name = trim(_text(body, "name") or "")
    email = _email(body)
    password = _text(body, "password") or ""

    if not 2 <= utf16_length(name) <= 60:
        errors["name"] = "Name must be between 2 and 60 characters"
    if not _EMAIL_PATTERN.fullmatch(as_utf16_units(email)) or utf16_length(email) > 255:
        errors["email"] = "Enter a valid email address"
    if not 8 <= utf16_length(password) <= 72:
        # bcrypt only uses the first 72 bytes, so the length is capped explicitly.
        errors["password"] = "Password must be between 8 and 72 characters"  # noqa: S105 (a message, not a password)
    elif not _LETTER.search(password) or not _DIGIT.search(password):
        errors["password"] = "Password must contain at least one letter and one number"  # noqa: S105 (a message, not a password)

    if errors:
        raise AppError(400, INVALID_FIELDS_MESSAGE, errors)
    return RegisterInput(name, email, password)


def validate_login(body: object) -> LoginInput:
    errors: dict[str, str] = {}
    email = _email(body)
    password = _text(body, "password") or ""

    if not email:
        errors["email"] = "Email is required"
    if not password:
        errors["password"] = "Password is required"  # noqa: S105 (a message, not a password)

    if errors:
        raise AppError(400, INVALID_FIELDS_MESSAGE, errors)
    return LoginInput(email, password)
