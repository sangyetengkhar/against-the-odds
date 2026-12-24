"""Alembic's entry point, restricted to connections checked by app.db.migrations.

There is no database URL in the configuration and none is read from the environment: an
upgrade, downgrade or stamp runs only when the caller passes an open connection in
`config.attributes["connection"]`, inside a transaction that already holds the migration
lock. app.db.migrations does that after checking which database it is connected to, and the
test-database lifecycle does it only for against_the_odds_test. Run from the command line,
these commands stop here, so they can never reach the development or production database by
accident. Offline SQL generation and autogenerate are refused too: migrations are written and
reviewed by hand.
"""

from alembic import context


class MigrationTargetError(RuntimeError):
    """Raised when Alembic is started without a connection checked by app.db.migrations."""


if context.is_offline_mode():
    raise MigrationTargetError(
        "Offline (--sql) migrations are not supported: migrations run only through app.db.migrations"
    )

connection = context.config.attributes.get("connection")
if connection is None:
    raise MigrationTargetError(
        "Migrations run only through app.db.migrations, on a connection it has checked; "
        "the Alembic command line has no database to connect to (see migrations/README.md)"
    )

# target_metadata stays None: there are no SQLAlchemy models, so autogenerate has nothing to
# compare and cannot write a migration. transactional_ddl: PostgreSQL runs DDL in transactions,
# so a failed migration leaves nothing behind; the caller's transaction covers every revision.
context.configure(connection=connection, target_metadata=None, transactional_ddl=True)
with context.begin_transaction():
    context.run_migrations()
