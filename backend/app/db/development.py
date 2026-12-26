"""Migrates the local development database, with the release command's own checks.

Run from backend/ (settings from backend/.env, APP_ENV=development):

    uv run --locked python -m app.db.development inspect
    uv run --locked python -m app.db.development adopt --confirm against_the_odds
    uv run --locked python -m app.db.development upgrade --confirm against_the_odds

It reaches only the development database: app.db.engine accepts no other host, port, database or
role in development, and any other APP_ENV is refused. Back the database up first (`pg_dump -Fc`).
`adopt` is for a database created by schema.sql: it records the baseline and then runs the later
revisions. As in app.db.release, everything happens in one transaction under the migration lock,
and a changed row count or sequence value rolls it back.
"""

import argparse
import sys
from collections.abc import Sequence
from typing import TextIO

from app.config import Settings
from app.db.engine import open_application_database
from app.db.release import ReleaseError, report_failures, run_change, run_inspect
from app.test_database_guard import DEVELOPMENT_DATABASE


def main(argv: Sequence[str] | None = None, *, settings: Settings | None = None, stdout: TextIO = sys.stdout) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.db.development", description=__doc__.split("\n\n")[0])
    parser.add_argument("action", choices=("inspect", "adopt", "upgrade"))
    parser.add_argument("--confirm", help=f"{DEVELOPMENT_DATABASE}, required for adopt and upgrade")
    arguments = parser.parse_args(argv)

    def out(line: str) -> None:
        print(line, file=stdout, flush=True)

    def work() -> int:
        current = settings or Settings()
        if current.app_env != "development":
            raise ReleaseError("This command is only for APP_ENV=development.")
        if arguments.action != "inspect" and arguments.confirm != DEVELOPMENT_DATABASE:
            raise ReleaseError(f"Refused: --confirm must be exactly {DEVELOPMENT_DATABASE}.")
        database = open_application_database(current)
        try:
            if arguments.action == "inspect":
                return run_inspect(database, out)
            return run_change(database, adopt=arguments.action == "adopt", out=out)
        finally:
            database.dispose()

    return report_failures(work, out)


if __name__ == "__main__":
    sys.exit(main())
