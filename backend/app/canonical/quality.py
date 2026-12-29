"""How good the historical data is for forecasts: what is complete, what is left out and why.

    uv run --locked python -m app.canonical.quality [--sample 10]

Development database only, in a READ ONLY transaction. The same dataset gives the same report, which starts
with the dataset's identity and contains no time of its own. `--sample` is the number of matches per season
for which everything known before kick-off is asked for, in both modes (0: none).

Complete does not mean correct: docs/football-data-validation.md says what was compared with other
publications, and report.py checks that each season is consistent.
"""

import argparse
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, LiteralString, TextIO

from sqlalchemy import Connection, text

from app.canonical.availability import QueryMode
from app.canonical.coverage import SeasonCoverage, season_coverage
from app.canonical.dataset import dataset_identity
from app.canonical.eligibility import (
    POLICY,
    POLICY_VERSION,
    USABLE_GROUND,
    Condition,
    Use,
    conditions,
    policy_fingerprint,
)
from app.canonical.fixtures import current_season_fixtures
from app.canonical.history import QUERY_VERSION, History, PreMatch, Query, Sufficiency
from app.canonical.managers import InCharge, kickoff_moment
from app.canonical.venues import VenueBasis
from app.config import Settings
from app.db.engine import open_application_database

_SEASONS: Final = text("""
    SELECT c.key AS competition, s.start_year FROM seasons s JOIN competitions c ON c.id = s.competition_id
    ORDER BY c.id, s.start_year
""")
_FACTS: Final[tuple[tuple[str, LiteralString], ...]] = (
    ("season formats", "stages"),
    ("teams of a season", "season_teams"),
    ("schedules", "fixture_schedules WHERE accepted"),
    ("results", "fixture_results WHERE accepted"),
    ("rulings", "fixture_rulings"),
    ("points decisions", "standings_adjustments"),
    ("managers' spells", "appointment_versions WHERE accepted"),
    ("teams' grounds", "team_venue_versions WHERE accepted"),
    ("season checks of grounds", "home_ground_checks"),
    ("grounds of single matches", "fixture_venues"),
    ("names of grounds", "venue_names"),
    ("capacities", "venue_capacities"),
)
_ISSUES: Final = text("""
    SELECT i.kind, c.key AS competition, s.start_year, h.name AS home, a.name AS away, i.detail
    FROM data_issues i
    JOIN seasons s ON s.id = i.season_id JOIN competitions c ON c.id = s.competition_id
    LEFT JOIN fixtures f ON f.id = i.fixture_id
    LEFT JOIN teams h ON h.id = f.home_team_id LEFT JOIN teams a ON a.id = f.away_team_id
    WHERE i.resolved_at IS NULL ORDER BY i.kind, c.id, s.start_year, h.name, a.name, i.detail
""")
_PERMISSIONS: Final = text("""
    SELECT d.key, d.licence_name, string_agg(p.operation || ' ' || p.decision, ', ' ORDER BY p.operation) AS decisions,
           (SELECT count(*) FROM source_revisions r WHERE r.source_id = d.id) AS revisions
    FROM data_sources d JOIN source_permissions p ON p.source_id = d.id GROUP BY d.id ORDER BY d.key
""")
_ONLY_CUP: Final = text("""
    SELECT count(*) FILTER (WHERE leagues = 0) AS only_cup, count(*) AS teams FROM (
      SELECT t.team_id, count(*) FILTER (WHERE c.kind = 'domestic_league') AS leagues
      FROM season_teams t JOIN seasons s ON s.id = t.season_id JOIN competitions c ON c.id = s.competition_id
      GROUP BY t.team_id) x
""")
_RULES: Final = text("SELECT status, count(*) FROM stage_rule_evidence GROUP BY status ORDER BY status")
_LIMITS: Final = (
    "Times are assumed, not observed: results count 3 hours after kick-off, schedules from the start of the match day, "
    "formats and participants from the first day of the season. An evaluation on them is not proven free of leakage.",
    "Schedules are the final ones. Earlier dates of postponed matches, and when a new date was announced, are "
    "not in the data, so rest and match load before a cutoff earlier than the match day are unknown.",
    "Domestic cups, the Europa and Conference League, internationals and friendlies are missing. Rest is an upper "
    "limit, and form covers these six competitions only.",
    "History starts with 2020-21. Teams new to the data (promoted, or in the Champions League only) have little of it.",
    "Manager dates may be the announcement, the contract or the first day. Few caretakers are marked as such.",
    "Most links between a team and its ground have no date in the source, so a model can use only a part.",
    "Capacities are mostly undated and then count as unknown.",
    "A silent correction the source made before our import cannot be seen.",
    "One main source for results: agreement with other publications was tested for samples only.",
)  # fmt: skip


@dataclass
class SeasonQuality:
    coverage: SeasonCoverage
    matches: int = 0
    usable: Counter[Use] = field(default_factory=Counter)
    conditions: Counter[Condition] = field(default_factory=Counter)
    left_out: list[tuple[int, int, list[str]]] = field(default_factory=list)  # labels: home, away, conditions
    half_times: int = 0

    @property
    def grounds(self) -> int:
        return sum(count for basis, count in self.coverage.venues.items() if basis in USABLE_GROUND)

    @property
    def grounds_for_models(self) -> int:
        return self.grounds - self.coverage.grounds_left_out.total()

    @property
    def managers_for_models(self) -> int:
        return self.coverage.managers[InCharge.ONE] - self.coverage.managers_left_out


def season_quality(connection: Connection, competition: str, start_year: int) -> SeasonQuality:
    quality = SeasonQuality(season_coverage(connection, competition, start_year))
    for fixture in current_season_fixtures(connection, competition, start_year):
        found = conditions(fixture)
        quality.matches += 1
        quality.conditions.update(found)
        quality.usable.update(use for use in Use if not found & POLICY[use])
        quality.half_times += fixture["half_time_home"] is not None
        if why := found & POLICY[Use.TRAINING_LABEL]:
            quality.left_out.append((fixture["home_team_id"], fixture["away_team_id"], sorted(why)))
    return quality


def pre_match_sample(
    connection: Connection, competition: str, start_year: int, size: int, mode: QueryMode
) -> list[PreMatch]:
    """What was known just before kick-off for matches spread evenly over the season."""
    fixtures = [f for f in current_season_fixtures(connection, competition, start_year) if f["kickoff_date"]]
    chosen = [fixtures[index * len(fixtures) // size] for index in range(size)] if fixtures else []
    return [
        History(connection, Query(kickoff_moment(f["kickoff_at"], f["kickoff_date"]), mode)).pre_match(f["fixture_id"])
        for f in chosen
    ]


def _answers(match: PreMatch) -> Mapping[str, Any]:
    teams = (match.home, match.away)
    return {
        "schedule": [match.schedule],
        "team matches": [team.matches for team in teams],
        "participation": [team.participation for team in teams],
        "rest": [team.rest for team in teams],
        "manager": [team.manager for team in teams],
        "meetings": [match.meetings],
        "standings": [match.standings],
        "knockout tie": [] if match.tie is None else [match.tie],
        "ground": [match.ground],
        "visitors' own ground": [match.away_team_ground],
    }


def write_quality(connection: Connection, out: Callable[[str], None], *, sample: int) -> None:
    identity = dataset_identity(connection)
    out(f"dataset {identity.dataset_id}")
    out(f"  schema {identity.schema_revision}, {identity.rows} rows, {len(identity.manifest)} pinned source revisions")
    out(f"  policy {POLICY_VERSION} ({policy_fingerprint()[:12]}), query version {QUERY_VERSION}")
    names = {row.id: row.name for row in connection.execute(text("SELECT id, name FROM teams"))}
    keys = [(row.competition, row.start_year) for row in connection.execute(_SEASONS)]
    seasons = {key: season_quality(connection, *key) for key in keys}

    out("")
    out("seasons: matches | usable as label, past performance, in a table, for rest, exact kick-off | half-time scores")
    out("         | managers (two per match): exactly one, usable for models | ground: known, usable for models")
    for key, season in [*seasons.items(), (("all", 0), _total(list(seasons.values())))]:
        uses = ", ".join(
            str(season.usable[use])
            for use in (Use.TRAINING_LABEL, Use.PAST_PERFORMANCE, Use.TABLE, Use.PLAYED, Use.KICKOFF_TIME)
        )
        managers = f"{season.coverage.managers[InCharge.ONE]}, {season.managers_for_models} of {2 * season.matches}"
        label = key[0] if key[0] == "all" else f"{key[0]} {key[1]}"
        out(
            f"  {label}: {season.matches} | {uses} | {season.half_times} | {managers} "
            f"| {season.grounds}, {season.grounds_for_models}"
        )

    out("")
    out("left out as a label for the outcome after 90 minutes (their dates stay usable)")
    for (competition, year), season in seasons.items():
        for home, away, why in season.left_out:
            out(f"  {competition} {year} {names[home]} v {names[away]}: {', '.join(why)}")
    total = _total(list(seasons.values()))
    out("matches by condition: " + ", ".join(f"{one.value} {total.conditions[one]}" for one in Condition))

    out("")
    out("grounds by what they rest on: " + ", ".join(f"{one.value} {total.coverage.venues[one]}" for one in VenueBasis))
    out("known grounds that no model may use, by reason")
    for doubts, count in sorted(total.coverage.grounds_left_out.items()):
        out(f"  {' and '.join(doubts)}: {count}")
    out(f"known managers that no model may use, because of their origin: {total.coverage.managers_left_out}")

    out("")
    out(
        "facts by how well their time is known: strict mode uses the first, reconstructed the first two, unknown nobody"
    )
    for title, table in _FACTS:
        query = text(f"SELECT availability, count(*) FROM {table} GROUP BY 1")  # noqa: S608 - module constant
        counts = Counter({row[0]: row[1] for row in connection.execute(query)})
        out(
            f"  {title}: verified {counts['verified']}, reconstructed {counts['reconstructed']}, "
            f"unknown {counts['unknown']}"
        )

    if sample:
        _write_sample(connection, out, keys, sample)

    out("")
    out("open issues")
    for issue in connection.execute(_ISSUES):
        match = f" {issue.home} v {issue.away}" if issue.home else ""
        out(f"  {issue.kind}: {issue.competition} {issue.start_year}{match}: {issue.detail}")

    out("")
    out("largest gaps: team-matches without exactly one manager, and home matches without a ground, all seasons")
    without_manager: Counter[int] = Counter()
    without_ground: Counter[int] = Counter()
    for season in seasons.values():
        for (team, _status), days in season.coverage.doubtful.items():
            without_manager[team] += len(days)
        without_ground.update(season.coverage.without_ground)
    for title, gaps in (("managers", without_manager), ("grounds", without_ground)):
        largest = sorted(gaps.items(), key=lambda gap: (-gap[1], names[gap[0]]))
        out(f"  {title}: {', '.join(f'{names[team]} {count}' for team, count in largest[:12])}")
        out(f"    {sum(gaps.values())} in total, over {len(gaps)} teams")
    teams = connection.execute(_ONLY_CUP).one()
    out(f"  history from the Champions League only: {teams.only_cup} of {teams.teams} teams")
    rules = ", ".join(f"{row.status} {row.count}" for row in connection.execute(_RULES))
    out(f"  competition rules by evidence: {rules}")

    out("")
    out("sources: licence, decisions, revisions read")
    for source in connection.execute(_PERMISSIONS):
        out(f"  {source.key} ({source.licence_name}): {source.decisions}; {source.revisions}")

    out("")
    out("limits for any evaluation of a model")
    for limit in _LIMITS:
        out(f"  - {limit}")


def _write_sample(
    connection: Connection, out: Callable[[str], None], keys: Sequence[tuple[str, int]], size: int
) -> None:
    out("")
    out(f"answers just before kick-off, for {size} matches of every season: sufficient / partial / insufficient")
    for mode in QueryMode:
        statuses: defaultdict[str, Counter[Sufficiency]] = defaultdict(Counter)
        reasons: defaultdict[str, Counter[str]] = defaultdict(Counter)
        for key in keys:
            for match in pre_match_sample(connection, *key, size, mode):
                for name, answers in _answers(match).items():
                    statuses[name].update(answer.status for answer in answers)
                    reasons[name].update(reason.value for answer in answers for reason in answer.reasons)
        out(f"  {mode.value}")
        for name, counts in statuses.items():
            why = ", ".join(f"{reason} {count}" for reason, count in sorted(reasons[name].items()))
            numbers = " / ".join(str(counts[status]) for status in Sufficiency)
            out(f"    {name}: {numbers}{f' ({why})' if why else ''}")


def _total(seasons: Sequence[SeasonQuality]) -> SeasonQuality:
    total = SeasonQuality(SeasonCoverage("all", 0))
    for season in seasons:
        total.matches += season.matches
        total.usable += season.usable
        total.conditions += season.conditions
        total.half_times += season.half_times
        total.coverage.managers += season.coverage.managers
        total.coverage.venues += season.coverage.venues
        total.coverage.managers_left_out += season.coverage.managers_left_out
        total.coverage.grounds_left_out += season.coverage.grounds_left_out
    return total


def main(argv: Sequence[str] | None = None, *, settings: Settings | None = None, stdout: TextIO = sys.stdout) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.canonical.quality", description=__doc__.split("\n")[0])
    parser.add_argument("--sample", type=int, default=10, help="matches per season asked about in both modes")
    arguments = parser.parse_args(argv)
    if arguments.sample < 0:
        parser.error("--sample cannot be negative")
    current = settings or Settings()
    if current.app_env != "development":
        print("Refused: this command is only for APP_ENV=development.", file=stdout)
        return 1
    database = open_application_database(current)
    try:
        with database.connect() as connection:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            write_quality(connection, lambda line: print(line, file=stdout, flush=True), sample=arguments.sample)
            return 0
    finally:
        database.dispose()


if __name__ == "__main__":
    sys.exit(main())
