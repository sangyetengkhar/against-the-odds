"""The application's way in to the canonical football data. Internal: no route uses it.

Two kinds of questions, kept apart:

- `HistoryReader.before(cutoff, mode)` gives app.canonical.history.History: only what was known before a
  moment. Everything that feeds a forecast or an evaluation goes through it.
- The other methods say what is known today about a finished season. They are for looking at history and must
  never be used to forecast a match of that season.

The existing pages, predictions and forecasts do not use this. They read the saved matches, also where a
canonical fixture exists. Which record has the say about a match is explicit: MatchIdentity.authority. The steps from
one to the other are in docs/application-integration.md.

Production's database may not have these tables yet, and creating the service reads nothing. `state()` says what
there is, and read() refuses instead of returning empty answers.
"""

from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import Connection, text

from app.canonical.availability import QueryMode
from app.canonical.eligibility import Condition, conditions
from app.canonical.fixtures import current_season_fixtures
from app.canonical.history import Answer, History, Manager, PastMatch, Query
from app.canonical.managers import FixtureManagers, season_managers
from app.canonical.quality import SeasonQuality, season_quality
from app.canonical.sources import Operation, require_permission
from app.canonical.standings import Table, current_standings
from app.canonical.ties import Tie, current_ties
from app.canonical.venues import VenueAnswer, season_venues
from app.db.engine import Database
from app.historical.identity import MatchIdentity, TeamIdentity, match_identities, team_identities


class HistoryState(StrEnum):
    NOT_INSTALLED = "not_installed"  # the tables do not exist: the database has an earlier revision
    EMPTY = "empty"
    AVAILABLE = "available"


class HistoryUnavailableError(RuntimeError):
    """There is no historical data in this database."""


class NotInHistoryError(LookupError):
    """The competition, season or match asked for is not there."""


@dataclass(frozen=True)
class SeasonSummary:
    competition: str  # key
    competition_name: str
    country_code: str | None  # None for a cup across countries
    start_year: int
    teams: int
    matches: int
    results: int  # matches with a score. Fewer than `matches`: the season is incomplete, or see `quality`


@dataclass(frozen=True)
class HistoricalTeam:
    id: int
    name: str
    country_code: str
    names: tuple[str, ...]  # every spelling the sources use


@dataclass(frozen=True)
class SeasonFixture:
    """A match with today's data. Scores are home first; None means not known, never 0."""

    id: int
    stage: str
    group: str | None
    home_team_id: int
    away_team_id: int
    kickoff_at: datetime | None
    kickoff_date: date | None
    outcome: str | None  # played, awarded, cancelled, ...
    score: tuple[int, int] | None  # after 90 minutes, or as awarded
    conditions: frozenset[Condition]  # such as a dispute
    sources: tuple[str, ...]


@dataclass(frozen=True)
class SourceUse:
    source: str
    licence: str
    facts: int  # schedules and results of the season, every version
    revisions: int
    availability: Mapping[str, int]  # verified, reconstructed, unknown -> facts


@dataclass(frozen=True)
class SavedMatchHistory:
    """What the history says about the teams of one of the application's own matches, as known at its kick-off.

    The match itself does not need a canonical fixture. A team that is not linked has None: look at `identity`.
    `data_until` is the last day before the kick-off with a match in the data, whatever the mode may use of it.
    Between the two, matches may be missing, so the newest match here need not be a team's last one, and no rest or
    form may be computed across the gap.
    """

    identity: MatchIdentity
    cutoff: datetime
    data_until: date | None
    home_matches: Answer[tuple[PastMatch, ...]] | None
    away_matches: Answer[tuple[PastMatch, ...]] | None
    home_manager: Answer[Manager] | None
    away_manager: Answer[Manager] | None
    meetings: Answer[tuple[PastMatch, ...]] | None


_INSTALLED: Final = text("SELECT to_regclass('public.fixtures') IS NOT NULL")
_ANY: Final = text("SELECT EXISTS (SELECT 1 FROM fixtures)")
_SEASONS: Final = text("""
    SELECT c.key AS competition, c.name AS competition_name, c.country_code, s.start_year,
           (SELECT count(*) FROM season_teams t WHERE t.season_id = s.id) AS teams,
           count(f.id) AS matches, count(r.full_time_home) AS results
    FROM seasons s
    JOIN competitions c ON c.id = s.competition_id
    LEFT JOIN fixtures f ON f.season_id = s.id
    LEFT JOIN LATERAL (
      SELECT full_time_home FROM fixture_results v WHERE v.fixture_id = f.id AND v.accepted ORDER BY v.id DESC LIMIT 1
    ) r ON TRUE
    GROUP BY c.id, s.id ORDER BY c.id, s.start_year
""")
_TEAMS: Final = text("""
    SELECT t.id, t.name, t.country_code,
           ARRAY(SELECT DISTINCT n.name FROM team_names n WHERE n.team_id = t.id ORDER BY n.name) AS names
    FROM season_teams st
    JOIN teams t ON t.id = st.team_id
    JOIN seasons s ON s.id = st.season_id JOIN competitions c ON c.id = s.competition_id
    WHERE c.key = :competition AND s.start_year = :start_year ORDER BY t.name
""")
_SOURCES: Final = text("""
    WITH facts AS (
      SELECT fixture_id, source_id, source_revision_id, availability FROM fixture_schedules
      UNION ALL SELECT fixture_id, source_id, source_revision_id, availability FROM fixture_results
    )
    SELECT d.key, d.licence_name, fact.availability, count(*) AS facts,
           array_agg(DISTINCT fact.source_revision_id) AS revisions
    FROM facts fact
    JOIN fixtures f ON f.id = fact.fixture_id
    JOIN seasons s ON s.id = f.season_id JOIN competitions c ON c.id = s.competition_id
    JOIN data_sources d ON d.id = fact.source_id
    WHERE c.key = :competition AND s.start_year = :start_year
    GROUP BY d.key, d.licence_name, fact.availability ORDER BY d.key
""")
_LAST_DAY: Final = text("""
    SELECT max(kickoff_date) FROM fixture_schedules WHERE accepted AND kickoff_date < CAST(:cutoff AS date)
""")
_KICKOFF: Final = text("SELECT kickoff_at FROM matches WHERE id = :match_id")


class HistoricalData:
    def __init__(self, database: Database) -> None:
        self._database = database

    def state(self) -> HistoryState:
        with self._database.connect() as connection:
            return _state(connection)

    @contextmanager
    def read(self) -> Iterator[HistoryReader]:
        """One consistent view of the data, read only. Holds a connection until the block ends."""
        with self._database.connect() as connection:
            connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            state = _state(connection)
            if state is not HistoryState.AVAILABLE:
                raise HistoryUnavailableError(f"No historical data in this database ({state.value})")
            yield HistoryReader(connection)


def _state(connection: Connection) -> HistoryState:
    if not connection.execute(_INSTALLED).scalar_one():
        return HistoryState.NOT_INSTALLED
    return HistoryState.AVAILABLE if connection.execute(_ANY).scalar_one() else HistoryState.EMPTY


class HistoryReader:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    # ---- as known at a moment ----

    def before(self, cutoff: datetime, mode: QueryMode, purpose: Operation = Operation.DERIVE) -> History:
        """The rules of history.py apply: nothing from the cutoff on, and no fallback between the modes."""
        return History(self._connection, Query(cutoff, mode, purpose))

    # ---- as known today ----

    def seasons(self) -> list[SeasonSummary]:
        return [SeasonSummary(**row) for row in self._connection.execute(_SEASONS).mappings()]

    def teams(self, competition: str, start_year: int) -> list[HistoricalTeam]:
        rows = self._connection.execute(_TEAMS, {"competition": competition, "start_year": start_year}).all()
        if not rows:
            raise NotInHistoryError(f"{competition} {start_year}")
        return [HistoricalTeam(row.id, row.name, row.country_code, tuple(row.names)) for row in rows]

    def fixtures(self, competition: str, start_year: int) -> list[SeasonFixture]:
        found = [_season_fixture(row) for row in self._season(competition, start_year)]
        require_permission(self._connection, Operation.DISPLAY, {source for one in found for source in one.sources})
        return found

    def standings(self, competition: str, start_year: int) -> list[Table]:
        """The final tables with the season's own rules. A place that the data cannot decide says so."""
        self._may_show(competition, start_year, "project")
        return current_standings(self._connection, competition, start_year)

    def ties(self, competition: str, start_year: int) -> dict[str, list[Tie]]:
        """The knockout ties by stage; empty for a league."""
        self._may_show(competition, start_year, "project")
        return current_ties(self._connection, competition, start_year)

    def managers(self, competition: str, start_year: int, mode: QueryMode) -> list[FixtureManagers]:
        """Both managers of every match, as known at its kick-off. `status` says how certain that is."""
        self._may_show(competition, start_year, "wikidata")
        return season_managers(self._connection, competition, start_year, mode)

    def grounds(self, competition: str, start_year: int, mode: QueryMode) -> dict[int, VenueAnswer]:
        """The ground of every match (fixture id -> answer), with what the answer rests on. Known is not the same as
        usable for a forecast: see eligibility.ground_doubts, which `before` applies."""
        self._may_show(competition, start_year, "wikidata")
        return season_venues(self._connection, competition, start_year, mode)

    def quality(self, competition: str, start_year: int) -> SeasonQuality:
        self._season(competition, start_year)
        return season_quality(self._connection, competition, start_year)

    def sources(self, competition: str, start_year: int) -> list[SourceUse]:
        """Where the season's schedules and results come from, and how well their times are known."""
        parameters = {"competition": competition, "start_year": start_year}
        facts: dict[tuple[str, str], Counter[str]] = {}
        revisions: dict[str, set[int]] = {}
        for row in self._connection.execute(_SOURCES, parameters):
            facts.setdefault((row.key, row.licence_name), Counter())[row.availability] += row.facts
            revisions.setdefault(row.key, set()).update(row.revisions)
        if not facts:
            raise NotInHistoryError(f"{competition} {start_year}")
        return [
            SourceUse(source, licence, counts.total(), len(revisions[source]), dict(counts))
            for (source, licence), counts in facts.items()
        ]

    # ---- the application's own matches ----

    def saved_teams(self, provider: str) -> dict[int, TeamIdentity]:
        """The provider's teams in the saved matches (provider's id -> identity)."""
        return team_identities(self._connection, provider)

    def saved_match(self, match_id: int) -> MatchIdentity:
        found = match_identities(self._connection, match_id)
        if not found:
            raise NotInHistoryError(f"match {match_id}")
        return found[0]

    def before_saved_match(self, match_id: int, mode: QueryMode) -> SavedMatchHistory:
        """The history of both teams up to the kick-off of a saved match, whether or not it has a fixture."""
        identity = self.saved_match(match_id)
        kickoff: datetime = self._connection.execute(_KICKOFF, {"match_id": match_id}).scalar_one()
        history = self.before(kickoff.astimezone(UTC), mode)
        home, away = (None if side is None else side.team_id for side in (identity.home, identity.away))
        own = identity.fixture_id
        return SavedMatchHistory(
            identity=identity,
            cutoff=history.query.cutoff,
            data_until=self._connection.execute(_LAST_DAY, {"cutoff": history.query.cutoff.date()}).scalar_one(),
            home_matches=None if home is None else history.team_matches(home, without=own),
            away_matches=None if away is None else history.team_matches(away, without=own),
            home_manager=None if home is None else history.manager(home),
            away_manager=None if away is None else history.manager(away),
            meetings=None if home is None or away is None else history.meetings(home, away, without=own),
        )

    # ---- shared ----

    def _season(self, competition: str, start_year: int) -> Sequence[Mapping[str, Any]]:
        rows = current_season_fixtures(self._connection, competition, start_year)
        if not rows:
            raise NotInHistoryError(f"{competition} {start_year}")
        return rows

    def _may_show(self, competition: str, start_year: int, *others: str) -> None:
        rows = self._season(competition, start_year)
        used = {source for row in rows for source in _sources(row)}
        require_permission(self._connection, Operation.DISPLAY, used | set(others))


def _sources(row: Mapping[str, Any]) -> Iterable[str]:
    return (source for source in (row["schedule_source"], row["result_source"]) if source is not None)


def _season_fixture(row: Mapping[str, Any]) -> SeasonFixture:
    home, away = row["full_time_home"], row["full_time_away"]
    return SeasonFixture(
        id=row["fixture_id"],
        stage=row["stage"],
        group=row["group_label"],
        home_team_id=row["home_team_id"],
        away_team_id=row["away_team_id"],
        kickoff_at=row["kickoff_at"],
        kickoff_date=row["kickoff_date"],
        outcome=row["outcome"],
        score=None if home is None or away is None else (home, away),
        conditions=conditions(row),
        sources=tuple(sorted(set(_sources(row)))),
    )
