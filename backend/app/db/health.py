"""The database part of the health check: a port of the `SELECT 1` in healthController.js.

Express reports the database as "unavailable" when the query fails for any reason. Here a
failure to reach or use the database (SQLAlchemy's errors, which wrap psycopg's, including a
pool timeout) and a connection refused by the identity checks count as unavailable. Other
errors, such as a lost test database lock, are not hidden: they propagate.

The public /api/health response is unchanged until Stage 4 ports the endpoint.
"""

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db.engine import Database, DatabaseConfigurationError

PING = text("SELECT 1")


def database_is_available(database: Database) -> bool:
    try:
        with database.connect() as connection:
            connection.execute(PING)
    except SQLAlchemyError, DatabaseConfigurationError:
        return False
    return True
