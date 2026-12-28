"""What the database holds, compared with the manifest, whether each season is complete and agrees with
itself, and how the existing matches would map.

    uv run --locked python -m app.canonical.report

Development database only, in a READ ONLY transaction. Exit status 1 if a season differs from the
manifest or contradicts itself.

These checks show that the data is consistent, not that it is true: a wrong score that the source
repeats everywhere passes them. The comparisons with other publications are described in
docs/football-data-foundation.md.
"""

import argparse
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, TextIO

from sqlalchemy import Connection, text

from app.canonical.fixtures import HalfTimeBasis, ResultBasis, current_season_fixtures
from app.canonical.openfootball import read_manifest, read_supplements
from app.canonical.standings import StandingsError, Table, TableStatus, current_standings
from app.canonical.ties import DecidedBy, current_ties
from app.canonical.training import Exclusion, training_results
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
    supplied = {(one.file.competition, one.file.start_year): one.supplies for one in read_supplements()}
    problems = []
    for file in read_manifest():
        row = stored.pop((file.competition, file.start_year), None)
        found = None if row is None else (row.matches, row.teams, row.with_score, row.without_result_row)
        with_score = file.with_score + supplied.get((file.competition, file.start_year), 0)
        expected = (file.matches, file.teams, with_score, 0)
        if found != expected:
            problems.append(f"{file.competition} {file.start_year}: {found}, expected {expected}")
    return problems + [f"{competition} {year}: not in the manifest" for competition, year in sorted(stored)]


@dataclass
class SeasonCheck:
    """One season computed from today's data."""

    competition: str
    start_year: int
    matches: int = 0
    results: int = 0
    by_ruling: int = 0  # results set or confirmed by a decision
    disputed: int = 0  # results on which sources disagree
    adjusted_teams: int = 0
    half_time_stated: int = 0
    half_time_derived: int = 0
    tables: int = 0
    undecided: int = 0  # teams whose place needs a play-off, or data we do not have
    ties: int = 0
    decided_by: Counter[DecidedBy] = field(default_factory=Counter)
    champion: int | None = None  # team id
    problems: list[str] = field(default_factory=list)

    @property
    def is_complete(self) -> bool:
        return self.results == self.matches and not self.problems


def check_season(connection: Connection, competition: str, start_year: int) -> SeasonCheck:
    check = SeasonCheck(competition, start_year)
    fixtures = current_season_fixtures(connection, competition, start_year)
    check.matches = len(fixtures)
    if not fixtures:
        check.problems.append("no matches")
        return check
    check.results = sum(fixture["full_time_home"] is not None for fixture in fixtures)
    check.by_ruling = sum(fixture["result_basis"] is ResultBasis.RULING for fixture in fixtures)
    check.disputed = sum(fixture["disputed"] for fixture in fixtures)
    check.half_time_stated = sum(fixture["half_time_basis"] is HalfTimeBasis.STATED for fixture in fixtures)
    check.half_time_derived = sum(fixture["half_time_basis"] is HalfTimeBasis.GOALLESS_MATCH for fixture in fixtures)
    try:
        tables = current_standings(connection, competition, start_year)
    except StandingsError as error:
        check.problems.append(str(error))
        return check
    check.problems += _table_problems(tables, fixtures)
    check.tables = len(tables)
    check.adjusted_teams = sum(row.adjustment != 0 for table in tables for row in table.rows)
    check.undecided = sum(row.undecided_by is not None for table in tables for row in table.rows)

    rounds = current_ties(connection, competition, start_year)
    if not rounds:
        leaders = [row.team_id for table in tables for row in table.rows if row.position == 1]
        check.champion = leaders[0] if len(leaders) == 1 else None
        return check
    qualified: dict[str, set[int]] = {}
    for row in (row for table in tables for row in table.rows if row.next_stage is not None):
        qualified.setdefault(str(row.next_stage), set()).add(row.team_id)
    order = list(rounds)
    for number, (stage, ties) in enumerate(rounds.items()):
        teams = {team for tie in ties for team in (tie.first, tie.second)}
        if teams != qualified.get(stage, set()):
            check.problems.append(f"{stage}: its teams are not those that qualified for it")
        check.problems += [f"{stage}: {tie.problem or 'not decided'}" for tie in ties if tie.winner is None]
        check.ties += len(ties)
        check.decided_by.update(tie.decided_by for tie in ties if tie.decided_by is not None)
        winners = {tie.winner for tie in ties if tie.winner is not None}
        if number + 1 < len(order):
            qualified.setdefault(order[number + 1], set()).update(winners)
        elif len(winners) == 1:
            check.champion = winners.pop()
    return check


def _table_problems(tables: Sequence[Table], fixtures: Sequence[Mapping[str, Any]]) -> list[str]:
    problems = [
        f"{table.stage} {table.group or ''}: {table.counted} of {table.expected} results"
        for table in tables
        if table.status is not TableStatus.FINAL
    ]
    group_of = {(table.stage, row.team_id): table.group for table in tables for row in table.rows}
    for table in tables:
        # Every table's goals and matches must add up, whoever computed them.
        if sum(row.goal_difference for row in table.rows) or sum(row.played for row in table.rows) != 2 * table.counted:
            problems.append(f"{table.stage} {table.group or ''}: the totals do not add up")
    stages = {table.stage for table in tables}
    across = [
        fixture
        for fixture in fixtures
        if fixture["stage"] in stages
        and group_of.get((fixture["stage"], fixture["home_team_id"]))
        != group_of.get((fixture["stage"], fixture["away_team_id"]))
    ]
    return problems + ([f"{len(across)} matches between teams of different groups"] if across else [])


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
    checks = [check_season(connection, file.competition, file.start_year) for file in read_manifest()]
    names = {row.id: row.name for row in connection.execute(text("SELECT id, name FROM teams"))}
    for check in checks:
        out(f"  {_season_line(check, names)}")
        problems += check.problems
    training = [training_results(connection, file.competition, file.start_year) for file in read_manifest()]
    excluded = Counter(
        {reason: sum(len(season.excluded.get(reason, ())) for season in training) for reason in Exclusion}
    )
    reasons = ", ".join(f"{reason.value} {count}" for reason, count in excluded.items())
    out(f"usable to train on the 90-minute result: {sum(len(s.usable) for s in training)}; excluded: {reasons}")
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


def _season_line(check: SeasonCheck, names: Mapping[int, str]) -> str:
    parts = [
        f"{check.results} of {check.matches} results ({check.by_ruling} by ruling)",
        f"half-time {check.half_time_stated} stated + {check.half_time_derived} derived",
        f"{check.tables} tables",
        *([f"{check.disputed} results disputed"] if check.disputed else []),
        *([f"{check.adjusted_teams} teams with points decisions"] if check.adjusted_teams else []),
        *([f"{check.undecided} places undecided"] if check.undecided else []),
    ]
    if check.ties:
        methods = ", ".join(f"{method.value} {count}" for method, count in sorted(check.decided_by.items()))
        parts.append(f"{check.ties} ties ({methods})")
    parts.append(f"champion {names.get(check.champion or 0, 'not decided')}")
    status = "complete" if check.is_complete else "PROBLEMS: " + "; ".join(check.problems or ["results missing"])
    return f"{check.competition} {check.start_year}: {', '.join(parts)}: {status}"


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
