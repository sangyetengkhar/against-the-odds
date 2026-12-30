"""Reads the historical data for experiments, once and read-only. The only module here that uses the database.

Inputs and outcomes are read by two functions and never travel together: read_dataset() gives what replay.py turns
into "what was known when", read_outcomes() gives what forecasts are scored against. Both refuse the final test
season (protocol.py), and both refuse data whose source does not allow training.
"""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final

from sqlalchemy import Connection, text

from app.canonical.dataset import DatasetIdentity, dataset_identity
from app.canonical.sources import Operation, is_allowed, require_permission
from app.canonical.spells import APPOINTMENTS, SpellHistory, read_history
from app.canonical.ties import Outcome
from app.canonical.training import outcome_labels, training_results
from app.config import Settings
from app.db.engine import Database, open_application_database
from research.protocol import require_readable

Row = Mapping[str, Any]


@dataclass(frozen=True)
class FixtureVersions:
    """One match with every accepted version of its schedule and result, oldest first, and its rulings."""

    ref: str  # the same in every database: competition/season/stage/home/away
    fixed: Row  # what never changes: ids, competition, season, stage, teams
    time_zone: str
    schedules: tuple[Row, ...]
    results: tuple[Row, ...]
    rulings: tuple[Row, ...]

    @property
    def id(self) -> int:
        number: int = self.fixed["fixture_id"]
        return number

    @property
    def start_year(self) -> int:
        year: int = self.fixed["start_year"]
        return year


@dataclass(frozen=True)
class League:
    """What the rules of a domestic league's season say, published before its first match."""

    matches: int  # of each team
    points_win: int
    points_draw: int
    in_danger: int  # places at the end of the table that lead down, or to a play-off against going down


@dataclass(frozen=True)
class Dataset:
    fixtures: tuple[FixtureVersions, ...]  # by ref
    season_teams: tuple[Row, ...]
    team_refs: Mapping[int, str]
    managers: SpellHistory
    allowed_sources: frozenset[str]  # for training
    points_decisions: tuple[Row, ...] = ()  # points deducted or given back, with the day each was published
    leagues: Mapping[tuple[str, int], League] = field(default_factory=dict)  # by competition and season

    @property
    def years(self) -> tuple[int, ...]:
        return tuple(sorted({fixture.start_year for fixture in self.fixtures}))

    def through(self, year: int) -> Dataset:
        """Without the matches and teams of later seasons."""
        return replace(
            self,
            fixtures=tuple(fixture for fixture in self.fixtures if fixture.start_year <= year),
            season_teams=tuple(row for row in self.season_teams if row["start_year"] <= year),
            points_decisions=tuple(row for row in self.points_decisions if row["start_year"] <= year),
            leagues={key: rules for key, rules in self.leagues.items() if key[1] <= year},
        )


_FIXTURES: Final = text("""
    SELECT f.id AS fixture_id, c.key AS competition, se.start_year, st.id AS stage_id, st.key AS stage,
           f.home_team_id, f.away_team_id, c.time_zone,
           EXISTS (SELECT 1 FROM data_issues i
                   WHERE i.fixture_id = f.id AND i.kind = 'conflict' AND i.resolved_at IS NULL) AS disputed
    FROM fixtures f
    JOIN stages st ON st.id = f.stage_id
    JOIN seasons se ON se.id = f.season_id
    JOIN competitions c ON c.id = se.competition_id
    WHERE se.start_year = ANY(:years)
""")
_SCHEDULES: Final = text("""
    SELECT v.fixture_id, v.kickoff_at, v.kickoff_date, v.kickoff_precision, v.group_label,
           v.availability AS schedule_availability, v.availability_basis AS schedule_basis, d.key AS schedule_source,
           v.available_at
    FROM fixture_schedules v JOIN data_sources d ON d.id = v.source_id
    WHERE v.accepted AND v.fixture_id = ANY(:fixtures) ORDER BY v.id
""")
_RESULTS: Final = text("""
    SELECT v.fixture_id, v.availability AS result_availability, v.availability_basis AS result_known_basis,
           d.key AS result_source, v.outcome, v.half_time_home, v.half_time_away, v.full_time_home, v.full_time_away,
           v.extra_time_home, v.extra_time_away, v.penalties_home, v.penalties_away, v.available_at
    FROM fixture_results v JOIN data_sources d ON d.id = v.source_id
    WHERE v.accepted AND v.fixture_id = ANY(:fixtures) ORDER BY v.id
""")
_RULINGS: Final = text("SELECT * FROM fixture_rulings WHERE fixture_id = ANY(:fixtures) ORDER BY decided_on")
_SEASON_TEAMS: Final = text("""
    SELECT m.team_id, c.key AS competition, c.kind, s.start_year, m.availability, m.availability_basis,
           d.key AS source, m.available_at
    FROM season_teams m
    JOIN seasons s ON s.id = m.season_id JOIN competitions c ON c.id = s.competition_id
    JOIN data_sources d ON d.id = m.source_id
    WHERE s.start_year = ANY(:years) ORDER BY s.start_year, c.key, m.team_id
""")
_POINTS_DECISIONS: Final = text("""
    SELECT c.key AS competition, s.start_year, a.team_id, st.key AS stage, a.points, a.decided_on, a.effective_on,
           a.availability, a.available_at
    FROM standings_adjustments a
    JOIN stages st ON st.id = a.stage_id
    JOIN seasons s ON s.id = a.season_id JOIN competitions c ON c.id = s.competition_id
    WHERE s.start_year = ANY(:years) ORDER BY a.decided_on, a.team_id, a.id
""")
_LEAGUES: Final = text("""
    SELECT c.key AS competition, s.start_year, st.matches_per_team, st.points_win, st.points_draw,
           (SELECT count(*) FROM stage_outcomes o
            WHERE o.stage_id = st.id AND o.outcome IN ('relegated', 'relegation_play_off')) AS in_danger
    FROM stages st
    JOIN seasons s ON s.id = st.season_id JOIN competitions c ON c.id = s.competition_id
    WHERE c.kind = 'domestic_league' AND st.kind = 'league' AND s.start_year = ANY(:years)
    ORDER BY s.start_year, c.key
""")
_TEAMS: Final = text("SELECT id, country_code, name FROM teams")
_SOURCES: Final = text("SELECT key FROM data_sources")


@contextmanager
def development_data() -> Iterator[Connection]:
    """The development database: one consistent, read-only view of it."""
    database = open_application_database(Settings())
    try:
        with read_only(database) as connection:
            yield connection
    finally:
        database.dispose()


@contextmanager
def read_only(database: Database) -> Iterator[Connection]:
    with database.connect() as connection:
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        yield connection


def read_identity(connection: Connection) -> DatasetIdentity:
    return dataset_identity(connection)


def read_dataset(connection: Connection, years: Iterable[int], *, freeze: Path | None = None) -> Dataset:
    """Every version of every fact of these seasons. When each was known is part of the row."""
    years = sorted(set(years))
    require_readable(years, freeze)
    fixtures = [dict(row) for row in connection.execute(_FIXTURES, {"years": years}).mappings()]
    chosen = {"fixtures": [row["fixture_id"] for row in fixtures]}
    schedules, results, rulings = (
        _by_fixture(dict(row) for row in connection.execute(query, chosen).mappings())
        for query in (_SCHEDULES, _RESULTS, _RULINGS)
    )
    sources = connection.execute(_SOURCES).scalars().all()
    allowed = frozenset(source for source in sources if is_allowed(connection, Operation.TRAIN, source))
    require_permission(
        connection, Operation.TRAIN, {row["result_source"] for versions in results.values() for row in versions}
    )
    teams = {row.id: f"{row.country_code} {row.name}" for row in connection.execute(_TEAMS)}
    found = []
    for row in fixtures:
        zone, number = row.pop("time_zone"), row["fixture_id"]
        ref = "/".join(
            (row["competition"], str(row["start_year"]), row["stage"], teams[row["home_team_id"]],
             teams[row["away_team_id"]])
        )  # fmt: skip
        found.append(
            FixtureVersions(ref, row, zone, schedules.get(number, ()), results.get(number, ()), rulings.get(number, ()))
        )
    return Dataset(
        fixtures=tuple(sorted(found, key=lambda fixture: fixture.ref)),
        season_teams=tuple(dict(row) for row in connection.execute(_SEASON_TEAMS, {"years": years}).mappings()),
        team_refs=teams,
        managers=read_history(connection, APPOINTMENTS, sorted(teams)),
        allowed_sources=allowed,
        points_decisions=tuple(
            dict(row) for row in connection.execute(_POINTS_DECISIONS, {"years": years}).mappings()
        ),
        leagues={
            (row.competition, row.start_year): League(
                row.matches_per_team, row.points_win, row.points_draw, row.in_danger
            )
            for row in connection.execute(_LEAGUES, {"years": years})
        },
    )  # fmt: skip


def read_outcomes(
    connection: Connection, competitions: Sequence[str], years: Iterable[int], *, freeze: Path | None = None
) -> dict[int, Outcome]:
    """The outcome after 90 minutes of every match that may be learned from or scored, by fixture id."""
    years = sorted(set(years))
    require_readable(years, freeze)
    return {
        number: label.after_90_minutes
        for year in years
        for competition in sorted(competitions)
        for number, label in outcome_labels(connection, competition, year).items()
        if label.after_90_minutes is not None
    }


def read_scores(
    connection: Connection, competitions: Sequence[str], years: Iterable[int], *, freeze: Path | None = None
) -> dict[int, tuple[int, int]]:
    """The goals after 90 minutes of the same matches, for models that forecast scores."""
    years = sorted(set(years))
    require_readable(years, freeze)
    return {
        fixture["fixture_id"]: (fixture["full_time_home"], fixture["full_time_away"])
        for year in years
        for competition in sorted(competitions)
        for fixture in training_results(connection, competition, year).usable
    }


def _by_fixture(rows: Iterable[dict[str, Any]]) -> dict[int, tuple[Row, ...]]:
    found: dict[int, list[Row]] = {}
    for row in rows:
        found.setdefault(row.pop("fixture_id"), []).append(row)
    return {number: tuple(versions) for number, versions in found.items()}
