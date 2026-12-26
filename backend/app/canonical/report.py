"""What the database holds, compared with the manifest, and how the existing matches would map.

    uv run --locked python -m app.canonical.report

Development database only, in a READ ONLY transaction. Exit status 1 if a season differs from the
manifest.
"""

import argparse
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, TextIO

from sqlalchemy import Connection, text

from app.canonical.openfootball import read_manifest
from app.config import Settings
from app.db.engine import open_application_database
from app.db.migrations import CANONICAL_TABLES

_SEASONS: Final = text("""
    SELECT c.key AS competition, s.start_year, count(*) AS matches,
           (SELECT count(*) FROM season_teams t WHERE t.season_id = s.id) AS teams,
           count(r.full_time_home) AS with_score,
           count(*) FILTER (WHERE r.id IS NULL) AS without_result_row
    FROM fixtures f
    JOIN seasons s ON s.id = f.season_id
    JOIN competitions c ON c.id = s.competition_id
    LEFT JOIN LATERAL (
      SELECT * FROM fixture_results v WHERE v.fixture_id = f.id AND v.accepted ORDER BY v.id DESC LIMIT 1
    ) r ON TRUE
    GROUP BY c.key, s.id, s.start_year
""")
_AVAILABILITY: Final = (
    "SELECT availability || ' (' || availability_basis || ')', count(*) FROM {} GROUP BY 1 ORDER BY 1"
)
_BREAKDOWNS: Final = (
    ("outcomes", text("SELECT outcome, count(*) FROM fixture_results WHERE accepted GROUP BY 1 ORDER BY 1")),
    ("result availability", text(_AVAILABILITY.format("fixture_results"))),
    ("schedule availability", text(_AVAILABILITY.format("fixture_schedules"))),
    ("kick-off precision", text("SELECT kickoff_precision, count(*) FROM fixture_schedules GROUP BY 1 ORDER BY 1")),
    (
        "issues",
        text("""
            SELECT kind || CASE WHEN resolved_at IS NULL THEN ' (open)' ELSE ' (resolved)' END, count(*)
            FROM data_issues GROUP BY 1 ORDER BY 1
        """),
    ),
    ("team spellings", text("SELECT method, count(*) FROM team_names GROUP BY 1 ORDER BY 1")),
    ("rule evidence", text("SELECT status, count(*) FROM stage_rule_evidence GROUP BY 1 ORDER BY 1")),
)


def season_differences(connection: Connection) -> list[str]:
    """Every season that does not hold exactly what its manifest entry says."""
    stored = {(row.competition, row.start_year): row for row in connection.execute(_SEASONS)}
    problems = []
    for file in read_manifest():
        row = stored.pop((file.competition, file.start_year), None)
        found = None if row is None else (row.matches, row.teams, row.with_score, row.without_result_row)
        expected = (file.matches, file.teams, file.with_score, 0)
        if found != expected:
            problems.append(f"{file.competition} {file.start_year}: {found}, expected {expected}")
    return problems + [f"{competition} {year}: not in the manifest" for competition, year in sorted(stored)]


@dataclass
class ExistingMatchMapping:
    """How the application's matches relate to the canonical fixtures. Only computed, never stored."""

    linked: dict[int, int] = field(default_factory=dict)  # match id -> fixture id
    not_linked: Counter[str] = field(default_factory=Counter)
    unknown_teams: set[str] = field(default_factory=set)
    known_teams: set[str] = field(default_factory=set)
    different_kickoff: list[int] = field(default_factory=list)


def map_existing_matches(connection: Connection) -> ExistingMatchMapping:
    """Links a match by competition, season and the exact names of both teams, or not at all."""
    mapping = ExistingMatchMapping()
    names: dict[tuple[str | None, str], set[int]] = {}
    for country, name, team_id in connection.execute(text("SELECT country_code, name, team_id FROM team_names")):
        names.setdefault((country, name), set()).add(team_id)
    fixtures: dict[tuple[int, int, int], list[tuple[int, Any]]] = {}
    for row in connection.execute(
        text("""
            SELECT f.id, f.season_id, f.home_team_id, f.away_team_id, s.kickoff_at FROM fixtures f
            LEFT JOIN LATERAL (
              SELECT kickoff_at FROM fixture_schedules v WHERE v.fixture_id = f.id AND v.accepted
              ORDER BY v.id DESC LIMIT 1
            ) s ON TRUE
        """)
    ):
        fixtures.setdefault((row.season_id, row.home_team_id, row.away_team_id), []).append((row.id, row.kickoff_at))
    matches = connection.execute(
        text("""
            SELECT m.id, m.home_team, m.away_team, m.kickoff_at,
                   c.country_code, c.id AS competition_id, s.id AS season_id
            FROM matches m
            LEFT JOIN data_sources d ON d.key = 'football-data-org' AND m.provider = 'football-data'
            LEFT JOIN competition_external_ids x ON x.source_id = d.id AND x.external_id = m.league_id::text
            LEFT JOIN competitions c ON c.id = x.competition_id
            LEFT JOIN seasons s ON s.competition_id = c.id AND s.start_year = m.season
            ORDER BY m.id
        """)
    )
    for match in matches:
        if match.competition_id is None:
            mapping.not_linked["competition not in the canonical data"] += 1
            continue
        found = [names.get((match.country_code, name), set()) for name in (match.home_team, match.away_team)]
        for name, team_ids in zip((match.home_team, match.away_team), found, strict=True):
            (mapping.known_teams if len(team_ids) == 1 else mapping.unknown_teams).add(name)
        if match.season_id is None:
            mapping.not_linked["season not imported"] += 1
        elif any(len(team_ids) != 1 for team_ids in found):
            mapping.not_linked["team name not known exactly"] += 1
        else:
            candidates = fixtures.get((match.season_id, *(next(iter(team_ids)) for team_ids in found)), [])
            if len(candidates) != 1:
                mapping.not_linked[f"{len(candidates)} fixtures fit"] += 1
                continue
            mapping.linked[match.id] = candidates[0][0]
            if candidates[0][1] != match.kickoff_at:
                mapping.different_kickoff.append(match.id)
    return mapping


def write_report(connection: Connection, out: Callable[[str], None]) -> int:
    problems = season_differences(connection)
    out(f"seasons: {len(read_manifest())} in the manifest, {len(problems)} differences")
    for problem in problems:
        out(f"  {problem}")
    for title, query in _BREAKDOWNS:
        counts = ", ".join(f"{name} {count}" for name, count in connection.execute(query)) or "none"
        out(f"{title}: {counts}")

    mapping = map_existing_matches(connection)
    out(f"existing matches: {len(mapping.linked)} have a canonical fixture")
    for reason, count in sorted(mapping.not_linked.items()):
        out(f"  {count}: {reason}")
    out(f"  their teams: {len(mapping.known_teams)} known by exact name, {len(mapping.unknown_teams)} not")
    for name in sorted(mapping.unknown_teams):
        out(f"    not known: {name}")

    total = [0, 0]
    for table in reversed(CANONICAL_TABLES):
        size = connection.execute(
            text("SELECT pg_table_size(to_regclass(:name)), pg_indexes_size(to_regclass(:name))"), {"name": table}
        ).one()
        rows = connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608 - module constant
        out(f"  {table}: {rows} rows, table {size[0]:,} bytes, indexes {size[1]:,} bytes")
        total = [total[0] + size[0], total[1] + size[1]]
    database = connection.execute(text("SELECT pg_database_size(current_database())")).scalar_one()
    out(f"storage: tables {total[0]:,} + indexes {total[1]:,} = {sum(total):,} bytes")
    out(f"whole database: {database:,} bytes")
    return 1 if problems else 0


def main(argv: Sequence[str] | None = None, *, settings: Settings | None = None, stdout: TextIO = sys.stdout) -> int:
    argparse.ArgumentParser(prog="python -m app.canonical.report", description=__doc__.split("\n")[0]).parse_args(argv)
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
