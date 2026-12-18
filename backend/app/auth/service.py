"""Registration, login and the current user: a port of server/src/controllers/authController.js.

Uses the users repository (app.auth.repository) and keeps Express's order of work: the
duplicate check, then the password hash (outside any transaction), then the insert. Two
registrations racing for one email both pass the check; the unique index on LOWER(email)
refuses the second insert (SQLSTATE 23505), which the API answers with 409 "That record
already exists", as Express does.
"""

from typing import Any, Final

from app.auth import repository as users
from app.auth.passwords import dummy_hash, hash_password, password_matches
from app.auth.repository import PublicUser
from app.auth.tokens import TokenService
from app.auth.validation import LoginInput, RegisterInput
from app.db.engine import Database
from app.errors import AppError

DUPLICATE_EMAIL_MESSAGE: Final = "An account with this email already exists"
WRONG_CREDENTIALS_MESSAGE: Final = "Incorrect email or password"
ACCOUNT_GONE_MESSAGE: Final = "This account no longer exists"


class AuthService:
    def __init__(self, database: Database, tokens: TokenService) -> None:
        self._database = database
        self._tokens = tokens
        dummy_hash()  # computed now (once per process), so the first unknown-email login is not faster

    def register(self, data: RegisterInput) -> dict[str, Any]:
        if users.email_exists(self._database, data.email):
            raise AppError(409, DUPLICATE_EMAIL_MESSAGE)
        password_hash = hash_password(data.password)
        user = users.create_user(self._database, name=data.name, email=data.email, password_hash=password_hash)
        return {"user": user, "token": self._tokens.sign(user["id"])}

    def login(self, data: LoginInput) -> dict[str, Any]:
        found = users.find_user_with_hash_by_email(self._database, data.email)
        # The same work whether or not the account exists, and the same answer for both cases.
        stored_hash = found["passwordHash"] if found and found["passwordHash"] else dummy_hash()
        matches = password_matches(data.password, stored_hash)
        if found is None or not matches:
            raise AppError(401, WRONG_CREDENTIALS_MESSAGE)
        user = {key: value for key, value in found.items() if key != "passwordHash"}
        return {"user": user, "token": self._tokens.sign(found["id"])}

    def current_user(self, user_id: int) -> PublicUser:
        user = users.find_user_by_id(self._database, user_id)
        if user is None:
            raise AppError(404, ACCOUNT_GONE_MESSAGE)
        return user
