"""Helpers for the tests of the canonical tables."""

from typing import Any

from sqlalchemy import Connection, text

from app.db.engine import Database
from app.db.migrations import CANONICAL_TABLES


def empty_canonical_tables(database: Database) -> None:
    with database.transaction() as connection:
        for table in CANONICAL_TABLES:  # children first
            connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - module constant


def rows(connection: Connection, sql: str, **parameters: Any) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in connection.execute(text(sql), parameters)]


def counts(database: Database) -> dict[str, int]:
    with database.connect() as connection:
        return {
            table: connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608 - module constant
            for table in CANONICAL_TABLES
        }
