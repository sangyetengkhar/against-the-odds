"""What could be known before a match: one way in for every later model, forecast or experiment.

Ask with a Query: a cutoff, a mode and a purpose. Three rules hold for every answer.

- Only facts that were available *before* the cutoff count. A result published at the very moment of the
  cutoff does not, so matches that start together never see each other's results.
- Every answer says how sufficient it is, why, which sources it rests on, and which assumptions about
  time it needed. If there is too little, the answer is INSUFFICIENT and has no value. Nothing falls back
  to the other mode, to an older value or to a default.
- A source that does not allow the purpose contributes nothing.

Strict mode accepts only times with evidence. History imported in bulk has hardly any, so strict answers are
almost always insufficient. Reconstructed mode also accepts documented assumptions (a result is known 3
hours after kick-off). An evaluation built on it is an approximation, not proven free of leakage.

Four times are kept apart: when something happened (kick-off), from when it applies (the start of a spell, a
deduction's effective day), when it became public (available_at, which the cutoff is compared with), and when
we first saw it (the source revision, and verified corrections).

The outcome of the match itself is never here: see training.py. Nor is any feature, rating or weight.
What the data does not contain (domestic cups, the Europa League, friendlies, anything before 2020-21) cannot
be missed by this code, so a caller must know it: docs/historical-data-access.md.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from functools import cached_property
from typing import Any, Final

from sqlalchemy import Connection, text

from app.canonical.availability import AVAILABLE_FACT, Availability, QueryMode, as_of_parameters
from app.canonical.eligibility import (
    POLICY,
    USABLE_GROUND,
    USABLE_MANAGER,
    Condition,
    GroundDoubt,
    Use,
    conditions,
    ground_doubts,
    usable_evidence,
)
from app.canonical.fixtures import fixture_today, season_fixtures_as_of, team_fixtures_as_of
from app.canonical.managers import InCharge, ManagerAnswer, kickoff_moment, managers_as_of
from app.canonical.participation import season_team_ids
from app.canonical.sources import Operation, is_allowed
from app.canonical.standings import Table, TableStatus, standings_as_of
from app.canonical.ties import Score, aggregate_score, away_goals, ties_as_of
from app.canonical.venues import VenueAnswer, VenueBasis, fixture_ground, home_ground, venue_as_of
from app.canonical.wikidata import DateRange

# Raise it when the same data and query give another answer than before (experiments record it).
QUERY_VERSION: Final = 3


class CutoffError(ValueError):
    """The question would let the match itself, or what followed it, into its own forecast."""


class Sufficiency(StrEnum):
    SUFFICIENT = "sufficient"
    PARTIAL = "partial"  # usable, but read `reasons`
    INSUFFICIENT = "insufficient"  # no value


class Reason(StrEnum):
    NO_FACTS = "no_facts"  # nothing that this mode accepts was available before the cutoff
    ONLY_VERIFIED = "only_verified"  # strict mode: what else there was cannot be said
    RESULT_MISSING = "result_missing"  # a result that was due is not in the data, or awaits a ruling
    DISPUTED = "disputed"
    NO_DATE = "no_date"
    KICKOFF_IMPRECISE = "kickoff_imprecise"
    NOT_KNOWN_IF_PLAYED = "not_known_if_played"
    NO_MANAGER = "no_manager"  # a gap in the source, not a team without a manager
    SEVERAL_MANAGERS = "several_managers"
    UNCERTAIN_MANAGER = "uncertain_manager"
    START_IMPRECISE = "start_imprecise"  # the day the manager started is not known
    GROUND_UNKNOWN = "ground_unknown"
    GROUND_MOVED = "ground_moved"
    GROUND_UNDATED = "ground_undated"  # confirmed for the season, but the source does not say since when
    ORIGIN_UNCLEAR = "origin_unclear"  # the source names only Wikipedia as the statement's origin
    POSITION_LEFT_OUT = "position_left_out"  # the same, for the coordinates only
    CAPACITY_LEFT_OUT = "capacity_left_out"
    GROUPS_NOT_KNOWN = "groups_not_known"  # not named by the source, nor shown by the matches so far
    SOURCE_NOT_ALLOWED = "source_not_allowed"


@dataclass(frozen=True)
class Query:
    cutoff: datetime
    mode: QueryMode
    purpose: Operation = Operation.DERIVE

    def __post_init__(self) -> None:
        if self.cutoff.tzinfo is None:
            raise ValueError("a cutoff needs a time zone")
        if self.purpose not in (Operation.DERIVE, Operation.TRAIN):
            raise ValueError("history is read to derive forecasts or to train a model")
        object.__setattr__(self, "cutoff", self.cutoff.astimezone(UTC))  # one way to write each moment

    @property
    def last_moment(self) -> datetime:
        """The latest moment before the cutoff. PostgreSQL and Python both count in microseconds, so
        `available_at <= last_moment` means `available_at < cutoff`."""
        return self.cutoff - timedelta(microseconds=1)


@dataclass(frozen=True)
class Answer[T]:
    status: Sufficiency
    value: T | None  # None exactly when insufficient
    reasons: tuple[Reason, ...] = ()
    sources: tuple[str, ...] = ()
    # The weakest kind of time behind the value, and the assumptions it rests on.
    availability: Availability | None = None
    assumptions: tuple[str, ...] = ()


@dataclass(frozen=True)
class PastMatch:
    """Scores are home first and None when not known. extra_time is the score at its end."""

    fixture_id: int
    competition: str
    start_year: int
    stage: str
    home_team_id: int
    away_team_id: int
    kickoff_at: datetime | None
    kickoff_date: date | None  # where the competition is played
    half_time: Score | None
    regular_time: Score | None  # after 90 minutes; a ruling's score has the condition `ruling`
    extra_time: Score | None
    penalties: Score | None
    conditions: frozenset[Condition]
    sources: tuple[str, ...]
    availability: Availability
    assumptions: tuple[str, ...] = field(repr=False)

    def usable_for(self, use: Use) -> bool:
        return not self.conditions & POLICY[use]


@dataclass(frozen=True)
class Participation:
    competition: str
    start_year: int
    joined: bool | None  # new since the season before; None: that season is not known
    stages: tuple[str, ...]  # those with a match known by then


@dataclass(frozen=True)
class PointsDecision:
    """A deduction, or points given back, as published. It applies in the table from `effective_on`."""

    team_id: int
    stage: str
    points: int
    decided_on: date
    effective_on: date


@dataclass(frozen=True)
class Rest:
    """Since the last match in the data. Matches in other competitions are not in it, so the true rest can
    be shorter, never longer."""

    previous_fixture_id: int
    days: int  # between the two match days
    hours: float | None  # between the kick-offs; None unless both are exact


@dataclass(frozen=True)
class TieState:
    """Before this match. Goals from the view of its home team, extra time included."""

    leg: int
    legs: int
    aggregate: Score | None  # None before a first leg
    away_goals: Score | None  # goals each team scored away so far
    away_goals_rule: bool
    first_leg_id: int | None


@dataclass(frozen=True)
class Manager:
    manager_id: int
    name: str
    role: str  # 'not_stated' unless the source marks a caretaker or interim: many are not marked
    started: DateRange  # the source does not say if this is the announcement, the contract or the first day
    tenure_days: int | None


@dataclass(frozen=True)
class Ground:
    venue_id: int
    name: str
    basis: VenueBasis
    neutral: bool
    latitude: float | None
    longitude: float | None
    capacity: int | None  # None: the source has no figure dated for that day (most are undated)


@dataclass(frozen=True)
class Schedule:
    kickoff_at: datetime | None
    kickoff_date: date


@dataclass(frozen=True)
class TeamHistory:
    team_id: int
    matches: Answer[tuple[PastMatch, ...]]
    participation: Answer[tuple[Participation, ...]]
    rest: Answer[Rest]
    manager: Answer[Manager]


@dataclass(frozen=True)
class PreMatch:
    """Everything the data can say before one match. Its competition, stage and teams are the question
    itself. When it is played is only in `schedule`, if that was known."""

    fixture_id: int
    competition: str
    start_year: int
    stage: str
    query: Query
    schedule: Answer[Schedule]
    home: TeamHistory
    away: TeamHistory
    meetings: Answer[tuple[PastMatch, ...]]
    standings: Answer[tuple[Table, ...]]
    tie: Answer[TieState] | None  # None outside the knockout rounds
    ground: Answer[Ground]
    away_team_ground: Answer[Ground]  # where the visitors play at home, as the start of their journey


_SEASON_TEAMS: Final = text(f"""
    SELECT c.key AS competition, c.kind, s.start_year, fact.availability, fact.availability_basis, d.key AS source
    FROM season_teams fact
    JOIN seasons s ON s.id = fact.season_id JOIN competitions c ON c.id = s.competition_id
    JOIN data_sources d ON d.id = fact.source_id
    WHERE fact.team_id = :team AND {AVAILABLE_FACT} ORDER BY s.start_year, c.key
""")  # noqa: S608 - module constant
_POINTS: Final = text(f"""
    SELECT fact.team_id, st.key AS stage, fact.points, fact.decided_on, fact.effective_on
    FROM standings_adjustments fact
    JOIN stages st ON st.id = fact.stage_id
    JOIN seasons s ON s.id = fact.season_id JOIN competitions c ON c.id = s.competition_id
    WHERE c.key = :competition AND s.start_year = :start_year AND {AVAILABLE_FACT}
    ORDER BY fact.decided_on, fact.team_id, fact.id
""")  # noqa: S608 - module constant
_KNOCKOUT: Final = text("SELECT kind, legs, away_goals_rule FROM stages WHERE id = :stage")
_MANAGER_REASONS: Final = {
    InCharge.NONE: Reason.NO_MANAGER,
    InCharge.SEVERAL: Reason.SEVERAL_MANAGERS,
    InCharge.UNCERTAIN: Reason.UNCERTAIN_MANAGER,
}
# When each kind of statement about a ground counts as known (see import_wikidata.py).
_GROUND_TIMES: Final = {
    VenueBasis.MATCH: "start of the match day",
    VenueBasis.DATED: "end of the stated day",
    VenueBasis.SEASON_CHECK: "in use since the stated start, as a check of the season confirms",
}
_GROUND_DOUBTS: Final = {
    GroundDoubt.UNDATED: Reason.GROUND_UNDATED,
    GroundDoubt.ORIGIN: Reason.ORIGIN_UNCLEAR,
}
_NEEDS_RESULT: Final = frozenset({Condition.NO_RESULT, Condition.AWAITING_RULING})


class History:
    """Answers for one query. Holds nothing but the connection and what it has already read."""

    def __init__(self, connection: Connection, query: Query) -> None:
        self._connection = connection
        self.query = query
        self._allowed: dict[str, bool] = {}
        self._team_matches: dict[int, list[PastMatch]] = {}
        self._teams: dict[tuple[str, int], frozenset[int]] = {}

    # ---- matches ----

    def season_matches(self, competition: str, start_year: int) -> Answer[tuple[PastMatch, ...]]:
        """The season's matches that were known by then, whether they had a result or not, oldest first."""
        rows = season_fixtures_as_of(self._connection, competition, start_year, as_of=self._moment, mode=self._mode)
        return self._matches([past_match(row) for row in rows])

    def team_matches(self, team_id: int, *, without: int | None = None) -> Answer[tuple[PastMatch, ...]]:
        """The team's earlier matches in every competition, newest first; those without a date come last.
        A match that has started but whose result was not due yet is not a past match."""
        found = [
            match
            for match in reversed(self._known_matches(team_id))
            if Condition.NOT_YET not in match.conditions and match.fixture_id != without
        ]
        return self._matches(sorted(found, key=lambda match: match.kickoff_date is None))

    def meetings(self, team_id: int, other_id: int, *, without: int | None = None) -> Answer[tuple[PastMatch, ...]]:
        """Earlier matches between the two, newest first. NO_FACTS means none in the data, not none ever."""
        found = [
            match
            for match in reversed(self._known_matches(team_id))
            if other_id in (match.home_team_id, match.away_team_id)
            and Condition.NOT_YET not in match.conditions
            and match.fixture_id != without
        ]
        return self._matches(found)

    def _known_matches(self, team_id: int) -> list[PastMatch]:
        if team_id not in self._team_matches:
            self._team_matches[team_id] = self._read_team_matches(team_id)
        return self._team_matches[team_id]

    def _matches(self, matches: Sequence[PastMatch]) -> Answer[tuple[PastMatch, ...]]:
        allowed = tuple(match for match in matches if self._may_use(match.sources))
        reasons = [Reason.SOURCE_NOT_ALLOWED] if len(allowed) < len(matches) else []
        if not any(match.kickoff_date for match in allowed):  # a ruling alone does not make a history
            return _insufficient(*(reasons or [Reason.NO_FACTS]))
        found = frozenset[Condition]().union(*(match.conditions for match in allowed))
        reasons += [Reason.RESULT_MISSING] if found & _NEEDS_RESULT else []
        reasons += [Reason.DISPUTED] if Condition.DISPUTED in found else []
        return self._answer(
            allowed,
            reasons,
            sources=(source for match in allowed for source in match.sources),
            assumptions=(basis for match in allowed for basis in match.assumptions),
            is_list=True,
        )

    # ---- competitions ----

    def standings(self, competition: str, start_year: int) -> Answer[tuple[Table, ...]]:
        """One table per league stage or group, with the points decisions that applied and were public."""
        tables = standings_as_of(self._connection, competition, start_year, as_of=self._moment, mode=self._mode)
        without_group = self._season_teams(competition, start_year) - {
            r.team_id for table in tables for r in table.rows
        }
        if not tables:
            return _insufficient(Reason.GROUPS_NOT_KNOWN if without_group else Reason.NO_FACTS)
        matches = self.season_matches(competition, start_year)
        sources = set(matches.sources)
        if any(row.adjustment for table in tables for row in table.rows):
            sources.add("project")
        if Reason.SOURCE_NOT_ALLOWED in matches.reasons or not self._may_use(sources):
            return _insufficient(Reason.SOURCE_NOT_ALLOWED)
        reasons = [Reason.GROUPS_NOT_KNOWN] if without_group else []
        if any(table.status is TableStatus.INCOMPLETE or table.awaiting_ruling for table in tables):
            reasons.append(Reason.RESULT_MISSING)
        stages = {table.stage for table in tables}
        if any(match.stage in stages and Condition.DISPUTED in match.conditions for match in matches.value or ()):
            reasons.append(Reason.DISPUTED)
        return self._answer(
            tuple(tables), reasons, sources=sources, assumptions=("first day of the season", *matches.assumptions),
            is_list=True,
        )  # fmt: skip

    def points_decisions(self, competition: str, start_year: int) -> Answer[tuple[PointsDecision, ...]]:
        """The points decisions public by then. Their days of publication are verified, so strict mode has
        them too, although it has no table to apply them to."""
        if not self._may_use(["project"]):
            return _insufficient(Reason.SOURCE_NOT_ALLOWED)
        season = {"competition": competition, "start_year": start_year} | self._known
        found = tuple(PointsDecision(**row) for row in self._connection.execute(_POINTS, season).mappings())
        if not found:
            return _insufficient(Reason.NO_FACTS)
        return self._answer(found, [], sources=["project"], assumptions=[], is_list=True)

    def participation(self, team_id: int) -> Answer[tuple[Participation, ...]]:
        """The competitions the team was in, season by season, and the stages it was known to have reached."""
        rows = [row for row in self._read_participation(team_id) if self._may_use([row["source"]])]
        if not rows:
            return _insufficient(Reason.NO_FACTS)
        matches = self._known_matches(team_id)
        found = []
        for row in rows:
            key = (row["competition"], row["start_year"])
            before = self._season_teams(row["competition"], row["start_year"] - 1)
            joined = team_id not in before if before else None
            stages = dict.fromkeys(match.stage for match in matches if (match.competition, match.start_year) == key)
            found.append(Participation(*key, joined, tuple(stages)))
        return self._answer(
            tuple(found), [], sources=(row["source"] for row in rows),
            assumptions=(row["availability_basis"] for row in rows if row["availability"] != Availability.VERIFIED),
            is_list=True,
        )  # fmt: skip

    def _season_teams(self, competition: str, start_year: int) -> frozenset[int]:
        key = (competition, start_year)
        if key not in self._teams:
            self._teams[key] = self._read_season_teams(*key)
        return self._teams[key]

    def tie(self, fixture_id: int) -> Answer[TieState]:
        """The knockout tie as it stood before this match: after the first leg, or level at the start."""
        target = fixture_today(self._connection, fixture_id)
        stage = self._connection.execute(_KNOCKOUT, {"stage": target["stage_id"]}).one()
        if stage.kind != "knockout":
            raise ValueError("this match is not part of a knockout tie")
        season = (target["competition"], target["start_year"])
        pair = {target["home_team_id"], target["away_team_id"]}
        ties = ties_as_of(self._connection, *season, as_of=self._moment, mode=self._mode).get(target["stage"], [])
        known = [leg for tie in ties if {tie.first, tie.second} == pair for leg in tie.legs]
        before = [leg for leg in known if leg.fixture_id != fixture_id]
        if not known or len(before) >= stage.legs:  # not even that they would meet, or the legs do not fit
            return _insufficient(Reason.NO_FACTS)
        by_id = {match.fixture_id: match for match in self._known_matches(target["home_team_id"])}
        used = [by_id[leg.fixture_id] for leg in known]
        if not self._may_use(source for match in used for source in match.sources):
            return _insufficient(Reason.SOURCE_NOT_ALLOWED)
        if any(leg.full_time is None for leg in before):
            return _insufficient(Reason.RESULT_MISSING)
        home = target["home_team_id"]
        value = TieState(
            leg=len(before) + 1,
            legs=stage.legs,
            aggregate=aggregate_score(before, home, extra_time=True) if before else None,
            away_goals=away_goals(before, home, extra_time=True) if before else None,
            away_goals_rule=stage.away_goals_rule,
            first_leg_id=before[0].fixture_id if before else None,
        )
        return self._answer(
            value, [Reason.DISPUTED] if any(leg.disputed for leg in before) else [],
            sources=(source for match in used for source in match.sources),
            assumptions=(basis for match in used for basis in match.assumptions),
        )  # fmt: skip

    # ---- a team before a match ----

    def rest(self, team_id: int, kickoff_at: datetime | None, kickoff_date: date, *, exact: bool) -> Answer[Rest]:
        """How long ago the team last played, for a match at that time (`exact`: to the hour)."""
        dated = [match for match in self._known_matches(team_id) if match.kickoff_date is not None]
        past = [
            match
            for match in dated
            if (match.kickoff_date or date.max) < kickoff_date and Condition.CANCELLED not in match.conditions
        ]
        if not past:
            return _insufficient(Reason.NO_FACTS)
        last = past[-1]
        if not self._may_use(last.sources):
            return _insufficient(Reason.SOURCE_NOT_ALLOWED)
        if not last.usable_for(Use.PLAYED):
            return _insufficient(Reason.NOT_KNOWN_IF_PLAYED)
        assert last.kickoff_date is not None  # noqa: S101 - from `dated`
        hours = None
        if exact and last.usable_for(Use.KICKOFF_TIME) and kickoff_at is not None and last.kickoff_at is not None:
            hours = (kickoff_at - last.kickoff_at).total_seconds() / 3600
        value = Rest(last.fixture_id, (kickoff_date - last.kickoff_date).days, hours)
        reasons = [] if hours is not None else [Reason.KICKOFF_IMPRECISE]
        return self._answer(value, reasons, sources=last.sources, assumptions=last.assumptions, is_list=True)

    def manager(self, team_id: int) -> Answer[Manager]:
        """Who was in charge just before the cutoff. A later start or departure is not known here."""
        if not self._may_use(["wikidata"]):
            return _insufficient(Reason.SOURCE_NOT_ALLOWED)
        found = self._read_managers(team_id)
        if found.status not in USABLE_MANAGER or found.spell is None:
            nothing = found.status is InCharge.NONE and self._mode is QueryMode.STRICT
            return _insufficient(Reason.NO_FACTS if nothing else _MANAGER_REASONS[found.status])
        spell = found.spell
        if not usable_evidence(spell.evidence):
            return _insufficient(Reason.ORIGIN_UNCLEAR)
        tenure = found.tenure(self._moment.date())
        value = Manager(spell.subject_id, spell.name, spell.own["role"], spell.start, tenure)
        reasons = [Reason.START_IMPRECISE] if tenure is None else []
        return self._answer(value, reasons, sources=["wikidata"], assumptions=["end of the stated day"])

    # ---- grounds ----

    def ground(self, fixture_id: int) -> Answer[Ground]:
        """Where the match would be played, as known before the cutoff."""
        target = fixture_today(self._connection, fixture_id)
        return self._ground(fixture_ground(self._connection, target, self._moment, self._mode))

    def home_ground(self, team_id: int, competition: str, start_year: int) -> Answer[Ground]:
        """The team's own ground in that season. No journey is computed: positions are what the source has."""
        return self._ground(home_ground(self._connection, team_id, competition, start_year, self._moment, self._mode))

    def _ground(self, found: VenueAnswer) -> Answer[Ground]:
        if found.basis not in USABLE_GROUND or found.venue_id is None:
            if self._mode is QueryMode.STRICT:
                return _insufficient(Reason.NO_FACTS)
            return _insufficient(
                Reason.GROUND_MOVED if found.basis is VenueBasis.MOVED else Reason.GROUND_UNKNOWN,
            )
        if not self._may_use(found.sources):
            return _insufficient(Reason.SOURCE_NOT_ALLOWED)
        if doubts := ground_doubts(found):
            return _insufficient(*(_GROUND_DOUBTS[doubt] for doubt in doubts))
        venue = venue_as_of(self._connection, found.venue_id, self._moment, self._mode)
        reasons = []
        latitude, longitude, capacity = venue.latitude, venue.longitude, venue.capacity
        if latitude is not None and not usable_evidence(venue.position_evidence):
            latitude = longitude = None
            reasons.append(Reason.POSITION_LEFT_OUT)
        if capacity is not None and not usable_evidence(venue.capacity_evidence):
            capacity = None
            reasons.append(Reason.CAPACITY_LEFT_OUT)
        value = Ground(venue.id, venue.name, found.basis, found.neutral, latitude, longitude, capacity)
        return self._answer(value, reasons, sources=found.sources, assumptions=[_GROUND_TIMES[found.basis]])

    # ---- everything before one match ----

    def pre_match(self, fixture_id: int) -> PreMatch:
        target = fixture_today(self._connection, fixture_id)
        if target["kickoff_date"] is None:
            raise CutoffError("the match has no date, so no cutoff is certain to be before it")
        if self.query.cutoff > kickoff_moment(target["kickoff_at"], target["kickoff_date"]):
            raise CutoffError("the cutoff is after the kick-off")
        season = (target["competition"], target["start_year"])
        home, away = target["home_team_id"], target["away_team_id"]
        schedule = self._schedule(target)
        knockout = self._connection.execute(_KNOCKOUT, {"stage": target["stage_id"]}).one().kind == "knockout"
        return PreMatch(
            fixture_id, *season, target["stage"], self.query, schedule,
            home=self._team(home, fixture_id, schedule),
            away=self._team(away, fixture_id, schedule),
            meetings=self.meetings(home, away, without=fixture_id),
            standings=self.standings(*season),
            tie=self.tie(fixture_id) if knockout else None,
            ground=self.ground(fixture_id),
            away_team_ground=self.home_ground(away, *season),
        )  # fmt: skip

    def _team(self, team_id: int, fixture_id: int, schedule: Answer[Schedule]) -> TeamHistory:
        if schedule.value is None:
            rest: Answer[Rest] = _insufficient(Reason.NO_DATE)
        else:
            exact = Reason.KICKOFF_IMPRECISE not in schedule.reasons
            rest = self.rest(team_id, schedule.value.kickoff_at, schedule.value.kickoff_date, exact=exact)
        return TeamHistory(
            team_id,
            matches=self.team_matches(team_id, without=fixture_id),
            participation=self.participation(team_id),
            rest=rest,
            manager=self.manager(team_id),
        )

    def _schedule(self, target: Mapping[str, Any]) -> Answer[Schedule]:
        """The sources give the final date only, and it counts from the start of that day. Before, the match
        has no known kick-off: that it was once planned for another day is not in the data."""
        known = [m for m in self._known_matches(target["home_team_id"]) if m.fixture_id == target["fixture_id"]]
        if not known or known[0].kickoff_date is None:
            return _insufficient(Reason.NO_FACTS)
        if not self._may_use(known[0].sources):
            return _insufficient(Reason.SOURCE_NOT_ALLOWED)
        return self._answer(
            Schedule(known[0].kickoff_at, known[0].kickoff_date),
            [] if known[0].usable_for(Use.KICKOFF_TIME) else [Reason.KICKOFF_IMPRECISE],
            sources=known[0].sources, assumptions=known[0].assumptions,
        )  # fmt: skip

    # ---- what a team's history rests on, read for this moment. A bulk reader replaces these five. ----

    def _read_team_matches(self, team_id: int) -> list[PastMatch]:
        rows = team_fixtures_as_of(self._connection, team_id, as_of=self._moment, mode=self._mode)
        return [past_match(row) for row in rows]

    def _read_participation(self, team_id: int) -> Sequence[Mapping[str, Any]]:
        return [
            dict(row) for row in self._connection.execute(_SEASON_TEAMS, {"team": team_id} | self._known).mappings()
        ]

    def _read_season_teams(self, competition: str, start_year: int) -> frozenset[int]:
        return season_team_ids(self._connection, competition, start_year, as_of=self._moment, mode=self._mode)

    def _read_managers(self, team_id: int) -> ManagerAnswer:
        return managers_as_of(self._connection, team_id, self._moment, self._mode)

    def _read_permission(self, source: str) -> bool:
        return is_allowed(self._connection, self.query.purpose, source)

    # ---- shared ----

    @property
    def _mode(self) -> QueryMode:
        return self.query.mode

    @cached_property
    def _moment(self) -> datetime:
        return self.query.last_moment

    @cached_property
    def _known(self) -> dict[str, Any]:
        return as_of_parameters(self._moment, self._mode)

    def _may_use(self, sources: Iterable[str]) -> bool:
        for source in set(sources):
            if source not in self._allowed:
                self._allowed[source] = self._read_permission(source)
        return all(self._allowed[source] for source in set(sources))

    def _answer[T](
        self, value: T, reasons: Iterable[Reason], *, sources: Iterable[str], assumptions: Iterable[str],
        is_list: bool = False,
    ) -> Answer[T]:  # fmt: skip
        """`is_list`: the value says "these and no others", which strict mode cannot know."""
        strict = self._mode is QueryMode.STRICT
        assumed = () if strict else tuple(sorted(set(assumptions)))
        why = [*reasons, *([Reason.ONLY_VERIFIED] if strict and is_list else [])]
        return Answer(
            status=Sufficiency.PARTIAL if why else Sufficiency.SUFFICIENT,
            value=value,
            reasons=tuple(why),
            sources=tuple(sorted(set(sources))),
            availability=Availability.RECONSTRUCTED if assumed else Availability.VERIFIED,
            assumptions=assumed,
        )


def _insufficient(*reasons: Reason) -> Answer[Any]:
    return Answer(Sufficiency.INSUFFICIENT, None, reasons)


def past_match(row: Mapping[str, Any]) -> PastMatch:
    def score(name: str) -> Score | None:
        home, away = row[f"{name}_home"], row[f"{name}_away"]
        return None if home is None else (home, away)

    times = [
        (row["schedule_availability"], row["schedule_basis"]),
        (row["result_availability"], row["result_known_basis"]),
    ]
    assumed = [basis for availability, basis in times if availability == Availability.RECONSTRUCTED]
    return PastMatch(
        fixture_id=row["fixture_id"],
        competition=row["competition"],
        start_year=row["start_year"],
        stage=row["stage"],
        home_team_id=row["home_team_id"],
        away_team_id=row["away_team_id"],
        kickoff_at=None if row["kickoff_at"] is None else row["kickoff_at"].astimezone(UTC),
        kickoff_date=row["kickoff_date"],
        half_time=score("half_time"),
        regular_time=score("full_time"),
        extra_time=score("extra_time"),
        penalties=score("penalties"),
        conditions=conditions(row),
        sources=tuple(sorted({one for one in (row["schedule_source"], row["result_source"]) if one})),
        availability=Availability.RECONSTRUCTED if assumed else Availability.VERIFIED,
        assumptions=tuple(assumed),
    )
