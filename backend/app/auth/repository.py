"""Database access for the `users` table: a port of server/src/models/userModel.js.

Each function runs the same SQL as Express (only `$1` placeholders become named parameters)
and returns rows with the same camelCase keys, in the same order. Errors are not caught: a
duplicate email raises sqlalchemy.exc.IntegrityError, whose `.orig.sqlstate` is "23505", for
the Stage 4 error handler to map as Express does.

Only `find_user_with_hash_by_email` returns the password hash; it exists for login.
"""

from datetime import datetime
from typing import TypedDict, cast

from sqlalchemy import text

from app.db.engine import Database

# Columns that are safe to send to the client (never password_hash).
PUBLIC_COLUMNS = 'id, name, email, created_at AS "createdAt"'

CREATE_USER = text(
    "INSERT INTO users (name, email, password_hash) VALUES (:name, :email, :password_hash) "  # noqa: S608 - module constant only
    f"RETURNING {PUBLIC_COLUMNS}"
)
FIND_USER_WITH_HASH_BY_EMAIL = text(
    f'SELECT {PUBLIC_COLUMNS}, password_hash AS "passwordHash" FROM users WHERE LOWER(email) = LOWER(:email)'  # noqa: S608 - module constant only
)
FIND_USER_BY_ID = text(f"SELECT {PUBLIC_COLUMNS} FROM users WHERE id = :id")  # noqa: S608 - module constant only
EMAIL_EXISTS = text("SELECT 1 FROM users WHERE LOWER(email) = LOWER(:email)")


class PublicUser(TypedDict):
    """A user as the API may show it. createdAt is a timezone-aware datetime."""

    id: int
    name: str
    email: str
    createdAt: datetime


class UserWithHash(PublicUser):
    passwordHash: str


def create_user(database: Database, *, name: str, email: str, password_hash: str) -> PublicUser:
    """Inserts a user and returns the public columns. The email keeps the letter case it was given."""
    with database.transaction() as connection:
        row = connection.execute(CREATE_USER, {"name": name, "email": email, "password_hash": password_hash})
        return cast(PublicUser, dict(row.mappings().one()))


def find_user_with_hash_by_email(database: Database, email: str) -> UserWithHash | None:
    """Used only by login: includes the hash so it can be compared with bcrypt. Case-insensitive."""
    with database.connect() as connection:
        row = connection.execute(FIND_USER_WITH_HASH_BY_EMAIL, {"email": email}).mappings().first()
    return cast(UserWithHash, dict(row)) if row is not None else None


def find_user_by_id(database: Database, user_id: int) -> PublicUser | None:
    with database.connect() as connection:
        row = connection.execute(FIND_USER_BY_ID, {"id": user_id}).mappings().first()
    return cast(PublicUser, dict(row)) if row is not None else None


def email_exists(database: Database, email: str) -> bool:
    """Case-insensitive, like the unique index on LOWER(email)."""
    with database.connect() as connection:
        return connection.execute(EMAIL_EXISTS, {"email": email}).first() is not None
