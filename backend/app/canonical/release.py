"""Loads the whole historical dataset into the production database: everything, or nothing.

Run from backend/ on a trusted machine, after `python -m app.db.release upgrade`, with production's
DATABASE_URL in the process environment only:

    APP_ENV=production DATABASE_URL=... uv run --locked python -m app.canonical.release verify
    ... python -m app.canonical.release check --files <folder> --snapshot <file> --confirm <database>@<host>
    ... python -m app.canonical.release load  --files <folder> --snapshot <file> --confirm <database>@<host>

- `verify` only reads: is the dataset there, and is it exactly the expected one?
- `check` does everything `load` does and rolls it back. It holds the same locks and writes the same rows
  for a moment, so it needs the same confirmation.
- `load` runs the four imports in one transaction and commits only if the result is the dataset named in
  expected_dataset.json: the same number of rows in every table and the same identity (app.canonical.dataset).
  Otherwise, and whenever it is interrupted, the database stays as it was, and it can simply be run again. If
  the dataset is already there, nothing is written.

Everything comes from local files with pinned checksums: nothing is downloaded. The rules of app.db.release
apply here too: production settings from the environment alone, verified TLS, the direct endpoint, an exact
confirmation, limits on waiting, safe output. It also refuses to keep rows from a source that does not
allow storing them, and it checks that the transaction wrote nothing to users, matches or predictions.

The application never imports this module: neither startup nor a deployment loads historical data.

Exit status: 0 done (or nothing to do), 1 refused or failed with nothing changed, or different; 2 bad usage.
"""

import argparse
import json
import os
import sys
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TextIO

from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from app.canonical.dataset import dataset_identity
from app.canonical.identity import IdentityConflictError
from app.canonical.import_openfootball import import_openfootball
from app.canonical.import_wikidata import import_wikidata
from app.canonical.ingestion import ImportResult, IngestionError
from app.canonical.load_decisions import load_decisions
from app.canonical.load_reference import load_reference
from app.canonical.openfootball import SourceFile, Supplement, collect_file, read_manifest, read_supplements
from app.canonical.sources import Decision, Operation, SourcePermissionError
from app.canonical.wikidata import Snapshot, load_snapshot
from app.canonical.wikidata_review import Review, read_review
from app.config import Settings
from app.db.engine import Database, create_database_engine
from app.db.migrations import (
    APPLICATION_TABLES,
    CANONICAL_TABLES,
    SchemaState,
    head_revision,
    inspect_schema,
    take_migration_lock,
)
from app.db.release import (
    ReleaseError,
    check_confirmation,
    limit_waiting,
    release_settings,
    release_target,
    report_failures,
)

_LOG: Final = "ingestion_runs"  # when imports ran: not part of the dataset
# The provider's public numbers for the six competitions, entered by hand: they relate the application's saved
# matches to the competitions. Nothing else of this source is kept, because it does not say that it may be.
_WITHOUT_PERMISSION: Final = frozenset({("competition_external_ids", "football-data-org")})

Out = Callable[[str], None]


@dataclass(frozen=True)
class ExpectedDataset:
    dataset_id: str
    schema_revision: str
    rows: Mapping[str, int]


@dataclass(frozen=True)
class PinnedSources:
    """Every input, read and checked against its checksum before a connection opens."""

    files: Sequence[tuple[SourceFile, bytes]]
    supplements: Sequence[tuple[Supplement, bytes]]
    snapshot: Snapshot
    review: Review


def read_expected() -> ExpectedDataset:
    document = json.loads(Path(__file__).with_name("expected_dataset.json").read_text(encoding="utf-8"))
    return ExpectedDataset(document["dataset"], document["schema"], document["rows"])


def read_sources(files: Path, snapshot: Path) -> PinnedSources:
    def missing(url: str) -> bytes:
        raise IngestionError(f"{url} is not in the folder, and nothing is downloaded here")

    review = read_review()
    return PinnedSources(
        files=[(file, collect_file(file, files, missing)) for file in read_manifest()],
        supplements=[(one, collect_file(one.file, files, missing)) for one in read_supplements()],
        snapshot=load_snapshot(snapshot, review.snapshot_sha256),
        review=review,
    )


def import_all(connection: Connection, sources: PinnedSources, out: Out) -> int:
    """The four imports in their order, in the caller's transaction. Returns the number of rows changed."""
    steps: tuple[tuple[str, Callable[[], ImportResult]], ...] = (
        ("reference data", lambda: load_reference(connection, apply=True)),
        (
            "matches",
            lambda: import_openfootball(connection, sources.files, supplements=sources.supplements, apply=True),
        ),
        ("decisions", lambda: load_decisions(connection, apply=True)),
        ("managers and grounds", lambda: import_wikidata(connection, sources.snapshot, sources.review, apply=True)),
    )
    changed = 0
    for name, step in steps:
        started = time.monotonic()
        result = step()
        changed += result.inserted + result.updated
        out(
            f"{name}: inserted {result.inserted}, updated {result.updated}, unchanged {result.unchanged}"
            f" ({time.monotonic() - started:.1f} s)"
        )
    return changed


def row_counts(connection: Connection) -> dict[str, int]:
    return {
        table: connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608 - module constant
        for table in sorted(CANONICAL_TABLES)
        if table != _LOG
    }


def differences(connection: Connection, expected: ExpectedDataset) -> list[str]:
    counts = row_counts(connection)
    found = [
        f"{table}: {counts.get(table, 0)} rows instead of {expected.rows.get(table, 0)}"
        for table in sorted(counts.keys() | expected.rows.keys())
        if counts.get(table, 0) != expected.rows.get(table, 0)
    ]
    identity = dataset_identity(connection)
    if identity.dataset_id != expected.dataset_id:
        found.append(f"dataset {identity.dataset_id} instead of {expected.dataset_id}")
    return found


def rows_by_source(connection: Connection) -> dict[str, Counter[str]]:
    """Source -> table -> rows that name it as their origin."""
    found: dict[str, Counter[str]] = {}
    for table in sorted(set(CANONICAL_TABLES) - {_LOG, "source_permissions"}):
        columns = set(
            connection.execute(
                text("SELECT column_name FROM information_schema.columns WHERE table_schema = 'public'"
                     " AND table_name = :table"),
                {"table": table},
            ).scalars()
        )  # fmt: skip
        if "source_id" in columns:
            origin = "x.source_id"
        elif "source_revision_id" in columns:
            origin = "(SELECT v.source_id FROM source_revisions v WHERE v.id = x.source_revision_id)"
        else:
            continue
        for key, count in connection.execute(
            text(f"SELECT d.key, count(*) FROM {table} x JOIN data_sources d ON d.id = {origin} GROUP BY d.key")  # noqa: S608 - constants
        ):
            found.setdefault(key, Counter())[table] = count
    return found


def not_storable(connection: Connection) -> list[str]:
    allowed = set(
        connection.execute(
            text("SELECT d.key FROM source_permissions p JOIN data_sources d ON d.id = p.source_id"
                 " WHERE p.operation = :operation AND p.decision = :decision"),
            {"operation": Operation.STORE.value, "decision": Decision.ALLOWED.value},
        ).scalars()
    )  # fmt: skip
    return [
        f"{table}: {count} rows from {source}, which does not allow storing"
        for source, tables in sorted(rows_by_source(connection).items())
        for table, count in sorted(tables.items())
        if source not in allowed and (table, source) not in _WITHOUT_PERMISSION
    ]


def application_rows_written(connection: Connection) -> int:
    """By this session alone: what users do at the same time does not count.

    The counters can still hold what the session did just before, so only their change says something.
    """
    written: int = connection.execute(
        text("SELECT coalesce(sum(n_tup_ins + n_tup_upd + n_tup_del), 0) FROM pg_stat_xact_user_tables"
             " WHERE schemaname = 'public' AND relname = ANY(:tables)"),
        {"tables": list(APPLICATION_TABLES)},
    ).scalar_one()  # fmt: skip
    return written


def run_load(database: Database, sources: PinnedSources, expected: ExpectedDataset, *, apply: bool, out: Out) -> int:
    with database.connect() as connection:
        transaction = connection.begin()
        try:
            limit_waiting(connection)
            take_migration_lock(connection)  # the schema cannot change underneath
            written_before = application_rows_written(connection)
            changed = import_all(connection, sources, out)
            if changed:
                # Without statistics the first questions about the new rows would be planned badly.
                connection.execute(text(f"ANALYZE {', '.join(CANONICAL_TABLES)}"))
            problems = differences(connection, expected) + not_storable(connection)
            if application_rows_written(connection) != written_before:
                problems.append("rows of users, matches or predictions were written")
            if problems:
                raise ReleaseError(
                    "Not the expected dataset; rolled back, nothing changed:\n  " + "\n  ".join(problems)
                )
            out(f"dataset {expected.dataset_id}: as expected, {sum(expected.rows.values())} rows")
            if not changed:
                out("nothing to do: the dataset is already there")
            elif not apply:
                out("check passed: rolled back, nothing changed")
            else:
                _commit(transaction.commit)
                out("committed")
        finally:
            if transaction.is_active:
                transaction.rollback()
    return 0


def _commit(commit: Callable[[], None]) -> None:
    try:
        commit()
    except SQLAlchemyError, KeyboardInterrupt:
        # The server may have committed just before the connection was lost.
        raise ReleaseError("The commit was not confirmed. Run verify to see whether the dataset is there.") from None


def run_verify(database: Database, expected: ExpectedDataset, out: Out) -> int:
    with database.connect() as connection:
        connection.execute(text("SET TRANSACTION READ ONLY"))
        limit_waiting(connection)
        report = inspect_schema(connection)
        if report.state is not SchemaState.MANAGED or report.revision != head_revision():
            out(f"no dataset: the schema is {report.state.value} at {report.revision}, not at {head_revision()}")
            return 1
        found = differences(connection, expected)
        for source, tables in sorted(rows_by_source(connection).items()):
            out(f"from {source}: " + ", ".join(f"{table} {count}" for table, count in sorted(tables.items())))
    if found:
        out("not the expected dataset:")
        for line in found:
            out(f"  {line}")
        return 1
    out(f"dataset {expected.dataset_id}: as expected, {sum(expected.rows.values())} rows")
    return 0


def parse_arguments(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m app.canonical.release", description=__doc__.split("\n")[0])
    parser.add_argument("action", choices=("verify", "check", "load"))
    parser.add_argument("--files", type=Path, help="folder with the pinned openfootball files")
    parser.add_argument("--snapshot", type=Path, help="the pinned Wikidata snapshot")
    parser.add_argument("--confirm", help="<database>@<host>, required for check and load")
    arguments = parser.parse_args(argv)
    if arguments.action != "verify" and not (arguments.files and arguments.snapshot):
        parser.error("check and load need --files and --snapshot")
    return arguments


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
        expected = read_expected()
        if arguments.action == "verify":
            database = open_database(settings)
            try:
                return run_verify(database, expected, out)
            finally:
                database.dispose()
        check_confirmation(target, arguments.confirm)
        try:
            sources = read_sources(arguments.files, arguments.snapshot)
            database = open_database(settings)
            try:
                return run_load(database, sources, expected, apply=arguments.action == "load", out=out)
            finally:
                database.dispose()
        except (IngestionError, IdentityConflictError, SourcePermissionError) as error:
            raise ReleaseError(f"failed, nothing changed: {error}") from None
        except OSError as error:
            raise ReleaseError(f"failed, nothing changed: {type(error).__name__} while reading the files") from None

    try:
        return report_failures(work, out)
    except KeyboardInterrupt:
        out("interrupted: nothing changed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
