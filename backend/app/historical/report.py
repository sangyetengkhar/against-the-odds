"""How the application's saved matches relate to the historical data.

    uv run --locked python -m app.historical.report

Development database only, in a READ ONLY transaction. Nothing is stored. Exit status 1 if a team needs a person:
one that nobody reviewed, or whose evidence contradicts itself.
"""

import argparse
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from typing import TextIO

from sqlalchemy import Connection, text

from app.config import Settings
from app.db.engine import open_application_database
from app.historical.identity import (
    COMPETITIONS_OF_PROVIDER,
    Authority,
    MatchStatus,
    TeamStatus,
    match_identities,
    team_identities,
)


def write_report(connection: Connection, out: Callable[[str], None]) -> int:
    to_review = 0
    for provider in COMPETITIONS_OF_PROVIDER:
        teams = team_identities(connection, provider)
        linked = Counter(team.status for team in teams.values())
        out(f"{provider}: {len(teams)} teams in the saved matches, {linked[TeamStatus.LINKED]} linked")
        for team in teams.values():
            if team.status is not TeamStatus.LINKED:
                out(f"  {team.status}: {' / '.join(team.names)}")
                to_review += team.status is not TeamStatus.WITHOUT_TEAM
    matches = match_identities(connection)
    authority = Counter(match.authority for match in matches)
    out(f"saved matches: {len(matches)}, {authority[Authority.CANONICAL]} have a canonical fixture")
    reasons = Counter(match.status for match in matches if match.status is not MatchStatus.LINKED)
    for reason, count in sorted(reasons.items()):
        out(f"  {reason}: {count}")
    different = [match.match_id for match in matches if match.same_kickoff is False]
    if different:
        out(f"  linked with another kick-off: {', '.join(map(str, different))}")
    return 1 if to_review else 0


def main(argv: Sequence[str] | None = None, *, settings: Settings | None = None, stdout: TextIO = sys.stdout) -> int:
    argparse.ArgumentParser(prog="python -m app.historical.report", description=__doc__.split("\n")[0]).parse_args(argv)
    current = settings or Settings()
    if current.app_env != "development":
        print("Refused: this command is only for APP_ENV=development.", file=stdout)
        return 1
    database = open_application_database(current)
    try:
        with database.connect() as connection:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            return write_report(connection, lambda line: print(line, file=stdout, flush=True))
    finally:
        database.dispose()


if __name__ == "__main__":
    sys.exit(main())
