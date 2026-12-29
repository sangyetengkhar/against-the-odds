"""The release-time migration command: inspect, adopt or upgrade the production database.

Run from backend/ on a trusted machine (Render's free plan has no shell, pre-deploy command or
one-off jobs), with production's DATABASE_URL in the process environment only:

    APP_ENV=production DATABASE_URL=... uv run --locked python -m app.db.release inspect
    ... python -m app.db.release adopt --confirm <database>@<host>
    ... python -m app.db.release upgrade --confirm <database>@<host>

Safety rules:

- Settings come from the process environment only, never from backend/.env (which holds the
  development and test URLs). APP_ENV must be production, and the URL passes every production
  rule (app.db.production): verified TLS, no local development or test database, and so on.
- Neon's pooled endpoint is refused: migrations use the direct endpoint, where session state
  and advisory locks behave normally (Neon's guidance for schema migrations and pg_dump).
- `inspect` runs in a READ ONLY transaction and changes nothing.
- `adopt` and `upgrade` change the database only when --confirm names exactly the database and
  host the URL points to, so a URL pasted for the wrong environment is refused before connecting.
  `adopt` accepts only a database created by schema.sql whose catalog equals the baseline
  (never a forced stamp); `upgrade` accepts an empty or already managed database. Both run in
  one transaction with the migration lock (app.db.migrations), a lock timeout (so a session
  holding a conflicting lock makes the command fail instead of wait), a statement timeout and a
  limit on an abandoned transaction (so a lost connection does not keep the locks),
  and compare row counts and sequence values before and after: any difference rolls back.
- Output is safe: database name, host, server version, schema state, catalog differences (object
  names only), row counts. Never the URL, the password or raw database error text.

Exit status: 0 done (or nothing to do), 1 refused or failed with nothing changed, 2 bad usage.
"""

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, TextIO

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from app.config import Settings
from app.db.engine import Database, DatabaseConfigurationError, connection_parameters, create_database_engine
from app.db.migrations import (
    MANAGED_TABLES,
    SchemaError,
    SchemaReport,
    SchemaState,
    head_revision,
    inspect_schema,
    take_migration_lock,
    upgrade,
)
from app.db.production import ProductionTarget, production_target

LOCK_TIMEOUT: Final = "5s"
STATEMENT_TIMEOUT: Final = "120s"
# If this machine disappears in the middle, the server ends the transaction and frees its locks by itself.
IDLE_TIMEOUT: Final = "5min"

# Row counts and sequence positions, read in the migration's own transaction. The table names
# are module constants, never input.
# Formatted only with MANAGED_TABLES (module constants), never with input.
_COUNT_QUERY: Final = "SELECT count(*) FROM {table}"
_SEQUENCES_QUERY: Final = text(
    "SELECT sequencename, last_value FROM pg_sequences WHERE schemaname = 'public' ORDER BY sequencename"
)
_SERVER_QUERY: Final = text("SELECT current_setting('server_version'), current_setting('TimeZone')")


class ReleaseError(RuntimeError):
    """Refused before anything changed; the message is safe to show."""


@dataclass(frozen=True)
class Snapshot:
    counts: tuple[tuple[str, int], ...]
    sequences: tuple[tuple[str, int | None], ...]


def release_settings(environ: Mapping[str, str]) -> Settings:
    """Production settings from the process environment alone (no .env file)."""
    if environ.get("APP_ENV") != "production":
        raise ReleaseError("Set APP_ENV=production for the release command (backend/.env is never read).")
    try:
        return Settings(_env_file=None)
    except ValueError:
        raise ReleaseError("The production settings in the environment are not valid.") from None


def release_target(settings: Settings, environ: Mapping[str, str]) -> ProductionTarget:
    try:
        target = production_target(connection_parameters(settings, environ=environ))
    except DatabaseConfigurationError as error:
        raise ReleaseError(str(error)) from None
    if target.pooled:
        raise ReleaseError("Use Neon's direct endpoint for migrations, not the pooled (-pooler) host.")
    return target


def check_confirmation(target: ProductionTarget, confirm: str | None) -> None:
    expected = f"{target.dbname}@{target.host}"
    if confirm != expected:
        raise ReleaseError(f"Refused: --confirm must be exactly {expected} (the database and host in DATABASE_URL).")


def snapshot(connection: Connection) -> Snapshot:
    counts = []
    for table in MANAGED_TABLES:
        exists = connection.execute(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": f"public.{table}"})
        if exists.scalar_one():
            count = connection.execute(text(_COUNT_QUERY.format(table=table))).scalar_one()
            counts.append((table, int(count)))
    rows = connection.execute(_SEQUENCES_QUERY)
    sequences = tuple((str(name), None if value is None else int(value)) for name, value in rows)
    return Snapshot(tuple(counts), sequences)


def preserved(before: Snapshot, after: Snapshot) -> bool:
    """Every table and sequence that existed keeps its rows and value; new tables start empty."""
    counts, sequences = dict(after.counts), dict(after.sequences)
    old_tables = dict(before.counts)
    return (
        all(counts.get(table) == count for table, count in before.counts)
        and all(name in sequences and sequences[name] == value for name, value in before.sequences)
        and all(count == 0 for table, count in after.counts if table not in old_tables)
    )


def limit_waiting(connection: Connection) -> None:
    connection.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
    connection.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
    connection.execute(text(f"SET LOCAL idle_in_transaction_session_timeout = '{IDLE_TIMEOUT}'"))


def describe(report: SchemaReport) -> list[str]:
    lines = [f"schema: {report.state.value}" + (f" at {report.revision}" if report.revision else "")]
    lines += [f"  difference: {problem}" for problem in report.problems]
    return lines


def describe_snapshot(state: Snapshot) -> list[str]:
    rows = ", ".join(f"{table} {count}" for table, count in state.counts) or "no application tables"
    sequences = ", ".join(f"{name} {value}" for name, value in state.sequences) or "none"
    return [f"rows: {rows}", f"sequences: {sequences}"]


def _inspect(connection: Connection, out: Callable[[str], None]) -> SchemaReport:
    version, zone = connection.execute(_SERVER_QUERY).one()
    out(f"server: PostgreSQL {version}, session time zone {zone}")
    report = inspect_schema(connection)
    for line in describe(report) + describe_snapshot(snapshot(connection)):
        out(line)
    return report


def run_inspect(database: Database, out: Callable[[str], None]) -> int:
    with database.connect() as connection:
        connection.execute(text("SET TRANSACTION READ ONLY"))
        limit_waiting(connection)
        report = _inspect(connection, out)
    head = head_revision()
    if report.state is SchemaState.UNMANAGED:
        out("next: adopt (the catalog equals the baseline)")
    elif report.state is SchemaState.EMPTY:
        out("next: upgrade builds the schema from the migrations")
    elif report.state is SchemaState.MANAGED:
        out("next: nothing to do" if report.revision == head else f"next: upgrade to {head}")
    else:
        out("next: STOP. The schema differs from every known state; it needs a reviewed plan, never a stamp.")
        return 1
    return 0


def run_change(database: Database, *, adopt: bool, out: Callable[[str], None]) -> int:
    with database.transaction() as connection:
        limit_waiting(connection)
        # Taken before inspecting, so a second run waits for the first and then sees its result.
        take_migration_lock(connection)
        before_report = _inspect(connection, out)
        if adopt and before_report.state is not SchemaState.UNMANAGED:
            if before_report.state is SchemaState.MANAGED:
                out("nothing to adopt: the database is already managed")
                return 0
            raise ReleaseError(f"adopt needs a schema.sql database; this one is {before_report.state.value}.")
        if not adopt and before_report.state is SchemaState.UNMANAGED:
            raise ReleaseError("This database was created by schema.sql: run adopt, not upgrade.")
        before = snapshot(connection)
        reached = upgrade(connection, adopt=adopt)
        after = snapshot(connection)
        if not preserved(before, after):
            raise ReleaseError("Rows or sequence values changed during the migration; rolled back.")
        for line in describe(reached):
            out(line)
    out("committed")
    return 0


def parse_arguments(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m app.db.release", description=__doc__.split("\n\n")[0])
    parser.add_argument("action", choices=("inspect", "adopt", "upgrade"))
    parser.add_argument("--confirm", help="<database>@<host>, required for adopt and upgrade")
    return parser.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] = os.environ,
    stdout: TextIO = sys.stdout,
    open_database: Callable[[Settings], Database] = lambda settings: Database(
        create_database_engine(settings, pool_size=1, max_overflow=0)
    ),
) -> int:
    try:
        arguments = parse_arguments(sys.argv[1:] if argv is None else argv)
    except SystemExit as exit_:
        return 2 if exit_.code else 0

    def out(line: str) -> None:
        print(line, file=stdout, flush=True)

    def work() -> int:
        settings = release_settings(environ)
        target = release_target(settings, environ)
        out(f"database {target.dbname} on {target.host}:{target.port} as {target.user}")
        if arguments.action != "inspect":
            check_confirmation(target, arguments.confirm)
        database = open_database(settings)
        try:
            if arguments.action == "inspect":
                return run_inspect(database, out)
            return run_change(database, adopt=arguments.action == "adopt", out=out)
        finally:
            database.dispose()

    return report_failures(work, out)


def report_failures(work: Callable[[], int], out: Callable[[str], None]) -> int:
    """Runs the command; a failure becomes a safe message and exit status 1."""
    try:
        return work()
    except ReleaseError as error:
        out(str(error))
    except SchemaError as error:
        out(f"refused: {error.args[0]}; nothing changed")
        for line in describe(error.report):
            out(line)
    except DatabaseConfigurationError as error:
        out(f"refused: {error}")
    except DBAPIError as error:
        sqlstate = getattr(error.orig, "sqlstate", None)
        out(f"failed: {type(error).__name__} ({type(error.orig).__name__}) sqlstate={sqlstate}; nothing changed")
    except SQLAlchemyError as error:
        out(f"failed: {type(error).__name__}; nothing changed")
    return 1


if __name__ == "__main__":
    sys.exit(main())
