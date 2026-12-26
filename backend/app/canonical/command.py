"""What the import commands share: the development database only, and a report without values."""

from collections.abc import Callable
from typing import TextIO

from app.canonical.ingestion import ImportResult, describe_failure
from app.config import Settings
from app.db.engine import Database, open_application_database


def run_command(
    work: Callable[[Database], ImportResult], *, apply: bool, settings: Settings | None, stdout: TextIO
) -> int:
    def out(line: str) -> None:
        print(line, file=stdout, flush=True)

    current = settings or Settings()
    if current.app_env != "development":
        out("Refused: this command is only for APP_ENV=development.")
        return 1
    database = open_application_database(current)
    try:
        result = work(database)
    except Exception as error:  # shown as a safe description, never with values
        out(f"failed, nothing changed: {describe_failure(error)}")
        return 1
    finally:
        database.dispose()
    for change in result.changes:
        out(change)
    for table, count in sorted((+result.inserted_by_table).items()):  # without zeros
        out(f"  {table}: {count} new")
    out(f"inserted {result.inserted}, updated {result.updated}, unchanged {result.unchanged}")
    out("committed" if apply else "dry run: nothing written (use --apply)")
    return 0
