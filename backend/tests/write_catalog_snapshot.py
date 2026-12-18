"""Writes migrations/catalog/<revision>.json for every revision, or checks them with --check.

app.db.migrations adopts or upgrades a database only when its catalog equals the snapshot of
its revision, so every new revision needs one. The snapshots are read from a real PostgreSQL
database, never written by hand: on the protected test database (guard, exclusive claim, the
same checks as the test reset), in ONE transaction that is always rolled back, this drops the
application tables, upgrades one revision at a time and reads the catalog after each. The
test database is left exactly as it was. Never run it while database tests run.

Command (from backend/): APP_ENV=test PYTHONPATH=. uv run --locked python tests/write_catalog_snapshot.py [--check]

Review every changed snapshot like a migration: it is what existing databases are held to.
tests/test_migrations.py also checks that the baseline snapshot equals what database/schema.sql
creates.
"""

import argparse
import json
import sys
from collections.abc import Callable
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from database_lifecycle import ProtectedTestDatabase

from app.config import Settings
from app.db import migrations

DESCRIPTION = (
    "Catalog of the schema at revision {revision}: written by tests/write_catalog_snapshot.py from "
    "PostgreSQL after upgrading an empty database. Never edit by hand."
)


def upgrade_to(target: str) -> Callable[[Config], None]:
    return lambda config: command.upgrade(config, target)


def read_snapshots(lifecycle: ProtectedTestDatabase) -> dict[str, dict[str, Any]]:
    config = migrations.alembic_config()
    revisions = [script.revision for script in ScriptDirectory.from_config(config).walk_revisions()]
    snapshots: dict[str, dict[str, Any]] = {}
    with lifecycle.database.connect() as connection:
        transaction = connection.begin()
        try:
            lifecycle.verify_before_destructive_setup(connection)
            lifecycle.drop_application_tables(connection)
            for revision in reversed(revisions):  # walk_revisions starts at the head
                migrations.run_alembic(connection, upgrade_to(revision), config)
                snapshots[revision] = migrations.read_catalog(connection)
        finally:
            transaction.rollback()  # always: the test database keeps its tables and rows
    return snapshots


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if a snapshot differs instead of writing it")
    arguments = parser.parse_args()

    lifecycle = ProtectedTestDatabase(Settings())
    lifecycle.start()
    try:
        snapshots = read_snapshots(lifecycle)
    finally:
        lifecycle.stop()

    directory = migrations.catalog_dir(migrations.alembic_config())
    stale = []
    for revision, catalog in snapshots.items():
        path = directory / f"{revision}.json"
        if arguments.check:
            current = migrations.catalog_snapshot(revision, migrations.alembic_config())
            if current != catalog:
                stale.append(revision)
            continue
        document = {"description": DESCRIPTION.format(revision=revision), **catalog}
        path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {path.name}")
    if stale:
        print(f"snapshots differ from the migrations: {', '.join(stale)}", file=sys.stderr)
        return 1
    if arguments.check:
        print(f"{len(snapshots)} snapshot(s) current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
