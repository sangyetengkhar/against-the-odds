"""Plays the past forward: at every cutoff, exactly what was known just before it.

A bulk version of app.canonical.history, which stays the reference: for the same cutoff both must give the same
answers (tests/research/test_replay.py). It differs in one thing only. History asks the database which versions were
available before one cutoff. Replay goes through all of them in the order in which they became available.

- Matches with the same cutoff are forecast together, before any of their results.
- A fact counts if it was available before the cutoff, not at it.
- The order never depends on generated ids: events are sorted by time and by the match's own name.

What was known about a team comes as `facts` with each match: a History whose reads about teams, about the matches of a
season and about points decisions are answered from memory. Tables, knockout ties and grounds are not replayed: ask
History for them.
"""

from bisect import insort
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, fields
from datetime import UTC, date, datetime, time, timedelta
from heapq import merge
from typing import Any, Final, NoReturn
from zoneinfo import ZoneInfo

from app.canonical.availability import ACCEPTED, Availability, QueryMode
from app.canonical.eligibility import Use
from app.canonical.fixtures import RESULT_KNOWN_AFTER, fixture_as_known
from app.canonical.history import Answer, History, PastMatch, PointsDecision, Query, Reason, Sufficiency, past_match
from app.canonical.managers import ManagerAnswer, in_charge, kickoff_moment
from app.canonical.sources import Operation
from research.dataset import Dataset, FixtureVersions, League, Row

_TICK: Final = timedelta(microseconds=1)  # the smallest step of a time in PostgreSQL and Python
_NO_SCHEDULE: Final = dict.fromkeys(
    ("kickoff_at", "kickoff_date", "kickoff_precision", "group_label", "schedule_availability", "schedule_basis",
     "schedule_source")
)  # fmt: skip
_NO_RESULT: Final = dict.fromkeys(
    ("result_availability", "result_known_basis", "result_source", "outcome", "half_time_home", "half_time_away",
     "full_time_home", "full_time_away", "extra_time_home", "extra_time_away", "penalties_home", "penalties_away")
)  # fmt: skip


@dataclass(frozen=True)
class Timing:
    """When a forecast is made, and how much later than recorded a result counts as known.

    Result times are assumptions (kick-off + 3 hours). The other timings here check that a finding does not
    depend on them. Verified times are never changed.
    """

    name: str
    whole_day: bool = False  # every forecast is made as the match day starts, not at the kick-off
    result_delay: timedelta = timedelta(0)
    # The Champions League files give one time for several matches of an evening. Those are then treated as if
    # only the day were known: forecast at its start, result known 3 hours after its end.
    shared_times_are_exact: bool = False

    def cutoff(self, fixture: FixtureVersions) -> datetime | None:
        """None: without a date no moment is certain to be before the match."""
        if not fixture.schedules or fixture.schedules[-1]["kickoff_date"] is None:
            return None
        final = fixture.schedules[-1]
        if self.whole_day or self._only_the_day(final):
            # Just after the day starts: from then on the source's date counts as known.
            return min(_day_start(final, fixture.time_zone) + _TICK, _kickoff(final))
        return _kickoff(final)

    def delay(self, schedule: Row, time_zone: str) -> timedelta:
        if self._only_the_day(schedule):
            end = _day_start(schedule, time_zone, days=1)
            return max(end - _kickoff(schedule), timedelta(0)) + self.result_delay
        return self.result_delay

    @property
    def longest_delay(self) -> timedelta:
        return self.result_delay + timedelta(0 if self.shared_times_are_exact else 1)

    def _only_the_day(self, schedule: Row) -> bool:
        return schedule["kickoff_precision"] == "time_carried" and not self.shared_times_are_exact


STANDARD: Final = Timing("standard")
START_OF_DAY: Final = Timing("start-of-day", whole_day=True)
RESULTS_A_DAY_LATER: Final = Timing("results-a-day-later", result_delay=timedelta(hours=24) - RESULT_KNOWN_AFTER)
AS_RECORDED: Final = Timing("as-recorded", shared_times_are_exact=True)  # what History assumes: to compare with it
SENSITIVITY: Final = (START_OF_DAY, RESULTS_A_DAY_LATER)
TIMINGS: Final[Mapping[str, Timing]] = {timing.name: timing for timing in (STANDARD, *SENSITIVITY)}


def _kickoff(schedule: Row) -> datetime:
    return kickoff_moment(schedule["kickoff_at"], schedule["kickoff_date"]).astimezone(UTC)


def _day_start(schedule: Row, time_zone: str, *, days: int = 0) -> datetime:
    day: date = schedule["kickoff_date"] + timedelta(days=days)
    return datetime.combine(day, time(), tzinfo=ZoneInfo(time_zone)).astimezone(UTC)


# ---- what a model sees ----


@dataclass(frozen=True)
class Season:
    """The teams of a new season, from its first day."""

    competition: str
    start_year: int
    teams: tuple[int, ...]
    joined: frozenset[int] | None  # not there the season before; None: that season is not known


@dataclass(frozen=True)
class Result:
    """A match as evidence of how two teams play, from the moment its result was known. Only results decided by
    play, not disputed, and from a source that allows training."""

    ref: str
    fixture_id: int
    competition: str
    start_year: int
    stage: str
    home_team_id: int
    away_team_id: int
    kickoff_date: date
    home_goals: int  # after 90 minutes
    away_goals: int


@dataclass(frozen=True)
class Match:
    """A match to forecast. `facts` answers for its cutoff only, and only until the replay moves on. Read
    kick-off times there (they are known from the match day) and keep nothing of it."""

    ref: str
    fixture_id: int
    competition: str
    start_year: int
    stage: str
    home_team_id: int
    away_team_id: int
    facts: ReplayedHistory = field(repr=False, compare=False)


@dataclass(frozen=True)
class Moment:
    """One cutoff: first learn what has become known since the one before, then forecast."""

    cutoff: datetime
    seasons: tuple[Season, ...]
    results: tuple[Result, ...]
    matches: tuple[Match, ...]


class ExpiredFactsError(RuntimeError):
    """A model kept the facts of an earlier match: they would now show what happened since."""


# ---- the replay ----


def replay(dataset: Dataset, timing: Timing = STANDARD, mode: QueryMode = QueryMode.RECONSTRUCTED) -> Iterator[Moment]:
    """Every cutoff in order. The last results of all, which no forecast follows, are not returned."""
    state = _State(dataset, timing, mode)
    by_cutoff: dict[datetime, list[FixtureVersions]] = {}
    for fixture in sorted(dataset.fixtures, key=lambda fixture: fixture.ref):
        cutoff = timing.cutoff(fixture)
        if cutoff is not None:
            by_cutoff.setdefault(cutoff, []).append(fixture)
    changes = iter(state.changes())
    pending = next(changes, None)
    for cutoff in sorted(by_cutoff):
        results = []
        while pending is not None and pending[0] < cutoff:
            results += state.apply(pending)
            pending = next(changes, None)
        query = Query(cutoff, mode, Operation.TRAIN)
        state.moment = query.last_moment
        facts = ReplayedHistory(state, query)
        yield Moment(
            cutoff,
            state.new_seasons(),
            tuple(results),
            tuple(
                Match(
                    fixture.ref, fixture.id, fixture.fixed["competition"], fixture.start_year, fixture.fixed["stage"],
                    fixture.fixed["home_team_id"], fixture.fixed["away_team_id"], facts,
                )
                for fixture in by_cutoff[cutoff]
            ),
        )  # fmt: skip
    state.moment = None


type _Change = tuple[datetime, int, FixtureVersions | tuple[str, int]]


class _State:
    """What is known, moved forward one change at a time."""

    def __init__(self, dataset: Dataset, timing: Timing, mode: QueryMode) -> None:
        self.dataset = dataset
        self.timing = timing
        self.mode = mode
        self.moment: datetime | None = None
        self._accepted = frozenset(status.value for status in ACCEPTED[mode])
        self._known: dict[int, tuple[tuple[bool, date, bool, datetime, int], PastMatch]] = {}
        self._by_team: dict[int, list[tuple[tuple[bool, date, bool, datetime, int], int]]] = {}
        self._by_season: dict[tuple[str, int], set[int]] = {}
        self._reported: set[int] = set()
        self._teams: dict[tuple[str, int], set[int]] = {}
        self._participation: dict[int, list[Row]] = {}
        self._new_seasons: list[tuple[str, int]] = []

    # ---- changes in the order of time ----

    def changes(self) -> Iterator[_Change]:
        """(when, order within a moment, what). A season's teams come before its matches."""
        seasons: list[_Change] = [
            (moment, 0, key)
            for moment, key in sorted(
                {
                    (row["available_at"], (row["competition"], row["start_year"]))
                    for row in self.dataset.season_teams
                    if row["availability"] in self._accepted
                }
            )
        ]
        fixtures: list[_Change] = [
            (moment, 1, fixture)
            for fixture in sorted(self.dataset.fixtures, key=lambda fixture: fixture.ref)
            for moment in self._moments(fixture)
        ]
        fixtures.sort(key=lambda change: change[0])  # stable: within a moment by the match's name
        yield from merge(seasons, fixtures, key=lambda change: change[:2])

    def _moments(self, fixture: FixtureVersions) -> set[datetime]:
        """Every time at which something about the match becomes known or a result falls due."""
        found = {row["available_at"] for row in fixture.schedules if row["schedule_availability"] in self._accepted}
        found |= {self._due(row, fixture) for row in fixture.schedules if row["kickoff_date"] is not None}
        found |= {self._result_known(row, fixture) for row in fixture.results if self._is_accepted(row)}
        found |= {row["available_at"] for row in fixture.rulings if row["availability"] in self._accepted}
        return found

    def _is_accepted(self, row: Row) -> bool:
        return row["result_availability"] in self._accepted

    def _due(self, schedule: Row, fixture: FixtureVersions) -> datetime:
        """The rule of fixtures.result_due, as a time."""
        if schedule["kickoff_at"] is not None:
            start: datetime = schedule["kickoff_at"]
        else:
            start = datetime.combine(schedule["kickoff_date"] + timedelta(days=1), time(), tzinfo=UTC)
        return start + RESULT_KNOWN_AFTER + self.timing.delay(schedule, fixture.time_zone)

    def _result_known(self, row: Row, fixture: FixtureVersions) -> datetime:
        known: datetime = row["available_at"]
        if row["result_availability"] == Availability.VERIFIED or not fixture.schedules:
            return known
        return known + self.timing.delay(fixture.schedules[0], fixture.time_zone)

    def apply(self, change: _Change) -> list[Result]:
        moment, _, what = change
        if isinstance(what, tuple):
            self._start_season(what, moment)
            return []
        match = self._as_known(what, moment)
        self._store(what, match)
        return self._report(what, match)

    # ---- matches ----

    def _as_known(self, fixture: FixtureVersions, moment: datetime) -> PastMatch | None:
        schedule = _newest(
            row for row in fixture.schedules
            if row["schedule_availability"] in self._accepted and row["available_at"] <= moment
        )  # fmt: skip
        result = _newest(
            row for row in fixture.results if self._is_accepted(row) and self._result_known(row, fixture) <= moment
        )
        rulings = [
            {**row, "known": row["availability"] in self._accepted and row["available_at"] <= moment}
            for row in fixture.rulings
        ]
        row = {**fixture.fixed, **(schedule or _NO_SCHEDULE), **(result or _NO_RESULT)}
        dated = schedule is not None and schedule["kickoff_date"] is not None
        known = fixture_as_known(
            row,
            rulings,
            due=dated and schedule is not None and self._due(schedule, fixture) <= moment,
            may_use_reconstructed=self.mode is QueryMode.RECONSTRUCTED,
        )
        return None if known is None else past_match(known)

    def _store(self, fixture: FixtureVersions, match: PastMatch | None) -> None:
        teams = (fixture.fixed["home_team_id"], fixture.fixed["away_team_id"])
        season = self._by_season.setdefault((fixture.fixed["competition"], fixture.start_year), set())
        season.discard(fixture.id)
        if fixture.id in self._known:
            key, _ = self._known.pop(fixture.id)
            for team in teams:
                self._by_team[team].remove((key, fixture.id))
        if match is None:
            return
        # The order of the reference: by date, then by time, with what is missing last.
        key = (
            match.kickoff_date is None,
            match.kickoff_date or date.max,
            match.kickoff_at is None,
            match.kickoff_at or datetime.max.replace(tzinfo=UTC),
            fixture.id,
        )
        self._known[fixture.id] = (key, match)
        season.add(fixture.id)
        for team in teams:
            insort(self._by_team.setdefault(team, []), (key, fixture.id))

    def _report(self, fixture: FixtureVersions, match: PastMatch | None) -> list[Result]:
        """A match is reported once, with the first score that may be used. A ruling months later does not take back
        how the teams played, and models that go forward could not forget it."""
        if (
            match is None
            or fixture.id in self._reported
            or not match.usable_for(Use.PAST_PERFORMANCE)
            or match.regular_time is None
            or match.kickoff_date is None
            or not self.dataset.allowed_sources.issuperset(match.sources)
        ):
            return []
        self._reported.add(fixture.id)
        return [
            Result(
                fixture.ref, fixture.id, match.competition, match.start_year, match.stage, match.home_team_id,
                match.away_team_id, match.kickoff_date, *match.regular_time,
            )
        ]  # fmt: skip

    def team_matches(self, team_id: int) -> list[PastMatch]:
        """Oldest first."""
        return [self._known[number][1] for _, number in self._by_team.get(team_id, [])]

    def season_matches(self, competition: str, start_year: int) -> list[PastMatch]:
        """Oldest first."""
        return [match for _, match in sorted(
            (self._known[number] for number in self._by_season.get((competition, start_year), ())),
            key=lambda one: one[0],
        )]  # fmt: skip

    def points_decisions(self, competition: str, start_year: int, moment: datetime) -> list[Row]:
        return [
            row for row in self.dataset.points_decisions
            if (row["competition"], row["start_year"]) == (competition, start_year)
            and row["availability"] in self._accepted and row["available_at"] <= moment
        ]  # fmt: skip

    # ---- seasons ----

    def _start_season(self, key: tuple[str, int], moment: datetime) -> None:
        rows = [
            row for row in self.dataset.season_teams
            if (row["competition"], row["start_year"]) == key and row["availability"] in self._accepted
            and row["available_at"] == moment
        ]  # fmt: skip
        self._teams.setdefault(key, set()).update(row["team_id"] for row in rows)
        for row in rows:
            found = self._participation.setdefault(row["team_id"], [])
            found.append(row)
            found.sort(key=lambda one: (one["start_year"], one["competition"]))
        self._new_seasons.append(key)

    def new_seasons(self) -> tuple[Season, ...]:
        """Those that started since the last cutoff."""
        found = tuple(self._season(*key) for key in self._new_seasons)
        self._new_seasons.clear()
        return found

    def _season(self, competition: str, start_year: int) -> Season:
        teams = self.season_teams(competition, start_year)
        before = self.season_teams(competition, start_year - 1)
        ordered = tuple(sorted(teams, key=lambda team: self.dataset.team_refs[team]))
        return Season(competition, start_year, ordered, teams - before if before else None)

    def season_teams(self, competition: str, start_year: int) -> frozenset[int]:
        return frozenset(self._teams.get((competition, start_year), ()))

    def participation(self, team_id: int) -> Sequence[Row]:
        return tuple(self._participation.get(team_id, ()))


def _newest(rows: Iterator[Row]) -> dict[str, Any] | None:
    """The last of the versions, without the time that selected it."""
    found = None
    for row in rows:
        found = row
    return None if found is None else {name: value for name, value in found.items() if name != "available_at"}


class _NoConnection:
    def __getattr__(self, name: str) -> NoReturn:
        raise NotImplementedError("the replay has no database: tables, ties and grounds come from History itself")


class ReplayedHistory(History):
    """The reference's answers about teams, from the replay's state instead of the database."""

    def __init__(self, state: _State, query: Query) -> None:
        super().__init__(_NoConnection(), query)  # type: ignore[arg-type]
        self._state = state

    def _current(self) -> _State:
        if self._state.moment != self.query.last_moment:
            raise ExpiredFactsError(f"these facts were for {self.query.cutoff:%Y-%m-%d %H:%M}")
        return self._state

    def season_matches(self, competition: str, start_year: int) -> Answer[tuple[PastMatch, ...]]:
        return self._matches(self._current().season_matches(competition, start_year))

    def points_decisions(self, competition: str, start_year: int) -> Answer[tuple[PointsDecision, ...]]:
        if not self._may_use(["project"]):
            return Answer(Sufficiency.INSUFFICIENT, None, (Reason.SOURCE_NOT_ALLOWED,))
        rows = self._current().points_decisions(competition, start_year, self.query.last_moment)
        if not rows:
            return Answer(Sufficiency.INSUFFICIENT, None, (Reason.NO_FACTS,))
        found = tuple(PointsDecision(**{f.name: row[f.name] for f in fields(PointsDecision)}) for row in rows)
        return self._answer(found, [], sources=["project"], assumptions=[], is_list=True)

    def season_teams(self, competition: str, start_year: int) -> frozenset[int]:
        return self._season_teams(competition, start_year)

    def match_day(self, match: Match) -> date | None:
        """The day of the match itself, where it is played. Known from the start of that day."""
        schedule = self._schedule({"home_team_id": match.home_team_id, "fixture_id": match.fixture_id}).value
        return None if schedule is None else schedule.kickoff_date

    def league(self, competition: str, start_year: int) -> League | None:
        """The rules of a domestic league's season. None before its first day, and for the Champions League."""
        state = self._current()
        return (
            state.dataset.leagues.get((competition, start_year))
            if self._season_teams(competition, start_year)
            else None
        )

    def with_hindsight(self) -> Dataset:
        """NOT what was known at the time: everything in the data. Only assumed.py may use it, for experiments that say
        so in their name (a test checks that nothing else does)."""
        return self._current().dataset

    def _read_team_matches(self, team_id: int) -> list[PastMatch]:
        return self._current().team_matches(team_id)

    def _read_participation(self, team_id: int) -> Sequence[Mapping[str, Any]]:
        return self._current().participation(team_id)

    def _read_season_teams(self, competition: str, start_year: int) -> frozenset[int]:
        return self._current().season_teams(competition, start_year)

    def _read_managers(self, team_id: int) -> ManagerAnswer:
        return in_charge(self._current().dataset.managers, team_id, self.query.last_moment, self.query.mode)

    def _read_permission(self, source: str) -> bool:
        return source in self._current().dataset.allowed_sources
