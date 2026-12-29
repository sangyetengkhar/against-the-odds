"""One import at a time, all or nothing, and a dry run unless told otherwise.

run_import opens the only transaction, takes the import lock and runs the work. A dry run does
everything and rolls back, so what it reports is what would happen. A successful run is recorded
in ingestion_runs in the same transaction; a failed one is rolled back and then recorded on its
own, with a safe description only (never a row's values or raw database error text).

Given a connection instead of the database, the import is one step of the caller's transaction, which
decides whether anything stays (app.canonical.release loads everything in one).
"""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

from app.canonical.identity import IdentityConflictError
from app.canonical.sources import SourcePermissionError
from app.db.engine import Database
from app.db.migrations import SchemaState, head_revision, inspect_schema

# pg_try_advisory_xact_lock key for imports: "ATO_INGT" in ASCII.
INGESTION_LOCK_KEY: Final = 0x41544F5F494E4754


class IngestionError(RuntimeError):
    """The import was refused or its data is not acceptable. The message is safe to show and store."""


@dataclass
class ImportResult:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    changes: list[str] = field(default_factory=list)  # one line per update, correction or conflict
    inserted_by_table: Counter[str] = field(default_factory=Counter)


_RECORD_RUN: Final = text("""
    INSERT INTO ingestion_runs
      (source_id, job, scope, status, started_at, finished_at, inserted, updated, unchanged, error)
    SELECT id, :job, :scope, :status, :started_at, clock_timestamp(), :inserted, :updated, :unchanged, :error
    FROM data_sources WHERE key = :source
""")


def run_import(
    database: Database | Connection,
    work: Callable[[Connection, ImportResult], None],
    *,
    source: str,
    job: str,
    scope: str,
    apply: bool,
) -> ImportResult:
    result = ImportResult()
    run = {"source": source, "job": job, "scope": scope}
    if isinstance(database, Connection):
        _run_step(database, work, result, run | {"started_at": _now(database)}, record=apply)
        return result
    with database.connect() as clock:
        started_at = _now(clock)
    try:
        with database.connect() as connection:
            transaction = connection.begin()
            try:
                _run_step(connection, work, result, run | {"started_at": started_at}, record=apply)
                if apply:
                    transaction.commit()
            finally:
                if transaction.is_active:
                    transaction.rollback()
    except Exception as error:
        if apply:
            _record_failure(database, run | {"started_at": started_at, "error": describe_failure(error)})
        raise
    return result


def _now(connection: Connection) -> datetime:
    moment: datetime = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    return moment


def _run_step(
    connection: Connection,
    work: Callable[[Connection, ImportResult], None],
    result: ImportResult,
    run: dict[str, object],
    *,
    record: bool,
) -> None:
    _prepare(connection)
    work(connection, result)
    if record:
        counts = {"inserted": result.inserted, "updated": result.updated, "unchanged": result.unchanged}
        row = run | counts | {"status": "succeeded", "error": None}
        if connection.execute(_RECORD_RUN, row).rowcount != 1:
            raise IngestionError(f"{run['source']} is not a registered source")


def describe_failure(error: Exception) -> str:
    if isinstance(error, DBAPIError):
        diagnostics = getattr(error.orig, "diag", None)
        constraint = getattr(diagnostics, "constraint_name", None)
        return f"{type(error.orig).__name__} sqlstate={getattr(error.orig, 'sqlstate', None)} constraint={constraint}"
    if isinstance(error, IngestionError | IdentityConflictError | SourcePermissionError):
        return str(error)  # our own messages, written to be shown
    return f"Unexpected {type(error).__name__}"


def _prepare(connection: Connection) -> None:
    if not connection.execute(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": INGESTION_LOCK_KEY}).scalar_one():
        raise IngestionError("Another import is running")
    report = inspect_schema(connection)
    if report.state is not SchemaState.MANAGED or report.revision != head_revision():
        raise IngestionError(f"The database schema is not at the latest revision ({report.state.value})")


def _record_failure(database: Database, run: dict[str, object]) -> None:
    # Before the first migration or the first import there is nowhere to record it.
    with database.transaction() as connection:
        if connection.execute(text("SELECT to_regclass('public.ingestion_runs') IS NOT NULL")).scalar_one():
            connection.execute(_RECORD_RUN, run | {"status": "failed", "inserted": 0, "updated": 0, "unchanged": 0})
