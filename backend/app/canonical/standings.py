"""League tables, computed from the results and decisions known at a moment. Nothing is stored.

rank() is the arithmetic: teams, results, points decisions and one season's rules give the table.
It knows no database and no clock. standings_as_of() gives it only what was public at that moment,
so a later result, ruling or points deduction cannot change an earlier table.

Teams that the rules, or our data, cannot separate share a position and say why (`undecided_by`).
No order is made up for them: disciplinary points, club coefficients, drawing lots and play-offs
are not in the data.
"""

from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from itertools import combinations, groupby
from typing import Any, Final, LiteralString

from sqlalchemy import Connection, text

from app.canonical.availability import AVAILABLE_FACT, QueryMode, as_of_parameters
from app.canonical.fixtures import ResultBasis, current_season_fixtures, result_due, season_fixtures_as_of


class StandingsError(RuntimeError):
    """The stored data cannot give a table: the groups of a group stage do not fit its format."""


# ---- the arithmetic ----


@dataclass(frozen=True)
class Played:
    """A result that counts for the table."""

    home: int
    away: int
    home_goals: int
    away_goals: int


@dataclass(frozen=True)
class TableRules:
    points_win: int
    points_draw: int
    tiebreakers: tuple[str, ...]
    head_to_head_after_all_meetings: bool
    meetings: int  # how often each pair of teams meets
    # Places where the order decides something: 17 stands for "between 17th and 18th".
    boundaries: frozenset[int] = frozenset()


@dataclass(frozen=True)
class Row:
    position: int
    team_id: int
    played: int
    won: int
    drawn: int
    lost: int
    goals_for: int
    goals_against: int
    adjustment: int  # points deducted or given back by a decision
    points: int
    # The criterion that would separate teams on the same position but cannot (yet).
    undecided_by: str | None = None
    # What the final position leads to. None: nothing, not final, or not decided.
    outcome: str | None = None
    next_stage: str | None = None

    @property
    def goal_difference(self) -> int:
        return self.goals_for - self.goals_against


@dataclass
class _Record:
    won: int = 0
    drawn: int = 0
    lost: int = 0
    goals_for: int = 0
    goals_against: int = 0
    away_goals_for: int = 0
    away_wins: int = 0

    def add(self, scored: int, conceded: int, *, away: bool) -> None:
        self.won += scored > conceded
        self.drawn += scored == conceded
        self.lost += scored < conceded
        self.goals_for += scored
        self.goals_against += conceded
        self.away_goals_for += scored if away else 0
        self.away_wins += away and scored > conceded

    def points(self, rules: TableRules) -> int:
        return self.won * rules.points_win + self.drawn * rules.points_draw


# Criteria that need data we do not have, or a match outside the table.
_NOT_IN_THE_DATA: Final = frozenset({"disciplinary", "club_coefficient", "drawing_of_lots", "play_off"})
_LEVEL: Final = "level_on_all_criteria"


def rank(
    teams: Collection[int],
    results: Sequence[Played],
    rules: TableRules,
    *,
    adjustments: Mapping[int, int] | None = None,
    complete: bool,
) -> list[Row]:
    """The table. `complete`: every match has been played, so the criteria for the end apply."""
    return _Ranking(teams, results, rules, adjustments or {}, complete=complete).rows()


class _Ranking:
    def __init__(
        self,
        teams: Collection[int],
        results: Sequence[Played],
        rules: TableRules,
        adjustments: Mapping[int, int],
        *,
        complete: bool,
    ) -> None:
        self._results = results
        self._rules = rules
        self._adjustments = adjustments
        self._complete = complete
        self._records = self._count(teams, results)
        self._points = {team: record.points(rules) + adjustments.get(team, 0) for team, record in self._records.items()}
        self._opponents: dict[int, list[int]] = {team: [] for team in teams}
        for result in results:
            self._opponents[result.home].append(result.away)
            self._opponents[result.away].append(result.home)

    @staticmethod
    def _count(teams: Collection[int], results: Iterable[Played]) -> dict[int, _Record]:
        records = {team: _Record() for team in teams}
        for result in results:
            records[result.home].add(result.home_goals, result.away_goals, away=False)
            records[result.away].add(result.away_goals, result.home_goals, away=True)
        return records

    def rows(self) -> list[Row]:
        rows: list[Row] = []
        for level in _split(self._records, self._points):
            for group, reason in self._resolve(level, self._rules.tiebreakers, position=len(rows) + 1):
                position = len(rows) + 1
                rows += [self._row(team, position, reason) for team in sorted(group)]
        return self._leave_to_play_off(rows)

    def _row(self, team: int, position: int, reason: str | None) -> Row:
        record = self._records[team]
        return Row(
            position=position,
            team_id=team,
            played=record.won + record.drawn + record.lost,
            won=record.won,
            drawn=record.drawn,
            lost=record.lost,
            goals_for=record.goals_for,
            goals_against=record.goals_against,
            adjustment=self._adjustments.get(team, 0),
            points=self._points[team],
            undecided_by=reason,
        )

    def _resolve(
        self, tied: list[int], criteria: tuple[str, ...], *, position: int, among: list[int] | None = None
    ) -> list[tuple[list[int], str | None]]:
        """Separates level teams, criterion by criterion. `among`: the teams whose matches against each
        other count as head-to-head. It stays the same while those criteria split the group."""
        if len(tied) == 1:
            return [(tied, None)]
        if not criteria:
            return [(tied, _LEVEL)]
        criterion, rest = criteria[0], criteria[1:]
        if criterion in _NOT_IN_THE_DATA:
            return [(tied, criterion)]
        if criterion == "play_off_for_title_or_relegation":  # see _leave_to_play_off
            return self._resolve(tied, rest, position=position, among=among)
        if criterion == "only_if_decisive":
            if not (self._complete and self._is_decisive(position, len(tied))):
                return [(tied, criterion)]
            return self._resolve(tied, rest, position=position, among=among)
        if criterion == "only_when_complete":
            if not self._complete:
                return [(tied, criterion)]
            return self._resolve(tied, rest, position=position, among=among)
        if criterion == "only_after_all_meetings":
            if not self._have_met(tied):
                return [(tied, criterion)]
            return self._resolve(tied, rest, position=position, among=among)
        if criterion == "head_to_head_among_still_tied":
            if among is not None and len(tied) < len(among):  # start again with the teams still level
                again = self._rules.tiebreakers[: self._rules.tiebreakers.index(criterion) + 1] + rest
                return self._resolve(tied, again, position=position)
            return self._resolve(tied, rest, position=position, among=among)
        if criterion.startswith("head_to_head"):
            among = among or tied
            if self._rules.head_to_head_after_all_meetings and not self._have_met(among):
                return self._resolve(tied, rest, position=position, among=among)
        found: list[tuple[list[int], str | None]] = []
        for group in _split(tied, self._values(criterion, tied, among)):
            start = position + sum(len(teams) for teams, _reason in found)
            found += self._resolve(group, rest, position=start, among=among)
        return found

    def _values(self, criterion: str, tied: list[int], among: list[int] | None) -> dict[int, int]:
        if criterion.startswith("head_to_head_"):
            pool = set(among or tied)
            mutual = [result for result in self._results if result.home in pool and result.away in pool]
            records = self._count(pool, mutual)
            return {team: self._value(criterion.removeprefix("head_to_head_"), records[team]) for team in tied}
        if criterion.startswith("opponents_"):
            name = criterion.removeprefix("opponents_")
            return {
                team: sum(
                    self._points[opponent] if name == "points" else self._value(name, self._records[opponent])
                    for opponent in self._opponents[team]
                )
                for team in tied
            }
        return {team: self._value(criterion, self._records[team]) for team in tied}

    def _value(self, name: str, record: _Record) -> int:
        match name:
            case "points":
                return record.points(self._rules)
            case "goal_difference":
                return record.goals_for - record.goals_against
            case "goals_for":
                return record.goals_for
            case "away_goals_for":
                return record.away_goals_for
            case "wins":
                return record.won
            case "away_wins":
                return record.away_wins
        raise ValueError(f"unknown tie-breaker {name}")

    def _have_met(self, teams: Collection[int]) -> bool:
        met = Counter(frozenset((result.home, result.away)) for result in self._results)
        return all(met[frozenset(pair)] >= self._rules.meetings for pair in combinations(teams, 2))

    def _is_decisive(self, position: int, count: int) -> bool:
        return any(position <= boundary < position + count - 1 for boundary in self._rules.boundaries)

    def _leave_to_play_off(self, rows: list[Row]) -> list[Row]:
        """Teams level on points on both sides of a deciding place play for it. The other criteria only
        say which two, and order the rest."""
        if not self._complete or "play_off_for_title_or_relegation" not in self._rules.tiebreakers:
            return rows
        for boundary in self._rules.boundaries:
            if boundary >= len(rows):
                continue
            pair = rows[boundary - 1 : boundary + 1]
            still_level = [row for row in rows if row.position in {row.position for row in pair}]
            if pair[0].points == pair[1].points and len(still_level) == 2:  # otherwise not even the two are known
                rows[boundary - 1 : boundary + 1] = [
                    replace(row, position=boundary, undecided_by="play_off") for row in pair
                ]
        return rows


def _split(teams: Iterable[int], values: Mapping[int, int]) -> list[list[int]]:
    """Groups of teams with the same value, highest first."""
    ordered = sorted(teams, key=lambda team: -values[team])
    return [list(group) for _value, group in groupby(ordered, key=lambda team: values[team])]


# ---- the table at a moment ----


class TableStatus(StrEnum):
    FINAL = "final"  # every match counts
    IN_PROGRESS = "in_progress"  # every result that was due counts
    INCOMPLETE = "incomplete"  # a result that was due is missing: positions may be wrong


class GroupBasis(StrEnum):
    STATED = "stated"  # the source names the group of each match
    DERIVED = "derived"  # it does not: teams that meet in the group stage are one group


def derived_groups(matches: Iterable[tuple[int, int]], size: int) -> list[frozenset[int]]:
    """The groups that these matches already show in full: teams linked by a match, directly or through others.
    Teams whose group is not complete yet are left out, so the answer rests on nothing but the matches given."""
    linked: dict[int, set[int]] = {}
    for home, away in matches:
        together = linked.get(home, {home}) | linked.get(away, {away})
        linked.update(dict.fromkeys(together, together))
    found = {frozenset(group) for group in linked.values()}
    if any(len(group) > size for group in found):
        raise StandingsError("The matches link more teams than a group has")
    return [group for group in found if len(group) == size]


@dataclass(frozen=True)
class Table:
    stage: str
    group: str | None  # the source's name for it; a derived group is named after its first team
    group_basis: GroupBasis | None
    status: TableStatus
    # reconstructed: when each result was public follows from an assumption (see availability.py), so
    # the table is a careful approximation, not proof of what was known. None: today's data.
    mode: QueryMode | None
    counted: int  # results in the table
    expected: int  # matches of the whole stage or group
    missing: tuple[int, ...]  # fixtures without a result that was due
    awaiting_ruling: tuple[int, ...]  # abandoned: no result until the decision
    unconfirmed_rules: Mapping[str, str]  # rule -> 'secondary' or 'assumed'; the rest are official
    rows: tuple[Row, ...]


_STAGES: Final[LiteralString] = """
    SELECT fact.*, c.kind AS competition_kind, s.id AS season FROM stages fact
    JOIN seasons s ON s.id = fact.season_id JOIN competitions c ON c.id = s.competition_id
    WHERE c.key = :competition AND s.start_year = :start_year AND fact.kind <> 'knockout' AND ({condition})
    ORDER BY fact.position
"""
_TEAMS: Final[LiteralString] = """
    SELECT fact.team_id FROM season_teams fact WHERE fact.season_id = :season AND ({condition}) ORDER BY fact.team_id
"""
# Stated by the source with each match. The draw comes before the first match (an assumption: the source does not
# date it), so they count as soon as the season's teams do.
_STATED_GROUPS: Final = text("""
    SELECT DISTINCT team.id AS team_id, v.group_label FROM fixtures f
    JOIN fixture_schedules v ON v.fixture_id = f.id AND v.accepted AND v.group_label IS NOT NULL
    CROSS JOIN LATERAL (VALUES (f.home_team_id), (f.away_team_id)) AS team (id)
    WHERE f.stage_id = :stage
""")
_NAMES: Final = text("SELECT id, country_code, name FROM teams WHERE id = ANY(:teams)")
_ADJUSTMENTS: Final[LiteralString] = """
    SELECT fact.team_id, sum(fact.points) AS points FROM standings_adjustments fact
    JOIN seasons s ON s.id = fact.season_id JOIN competitions c ON c.id = s.competition_id
    WHERE fact.stage_id = :stage AND fact.effective_on <= (:as_of AT TIME ZONE c.time_zone)::date AND ({condition})
    GROUP BY fact.team_id
"""
_OUTCOMES: Final = text("""
    SELECT o.position, o.outcome, n.key AS next_stage FROM stage_outcomes o LEFT JOIN stages n ON n.id = o.next_stage_id
    WHERE o.stage_id = :stage
""")
_UNCONFIRMED: Final = text(
    "SELECT rule, status FROM stage_rule_evidence WHERE stage_id = :stage AND status <> 'official' ORDER BY rule"
)


def standings_as_of(
    connection: Connection, competition: str, start_year: int, *, as_of: datetime, mode: QueryMode
) -> list[Table]:
    """The tables as they could be known at that moment: one per league stage or group.

    Empty when the season's teams and rules were not known yet, which includes strict mode for
    history that was imported later. A group that the source does not name is there from the day the matches
    known by then connect all its teams, never earlier.
    """
    fixtures = season_fixtures_as_of(connection, competition, start_year, as_of=as_of, mode=mode)
    return _tables(connection, competition, start_year, fixtures, AVAILABLE_FACT, as_of_parameters(as_of, mode), mode)


def current_standings(connection: Connection, competition: str, start_year: int) -> list[Table]:
    """The tables with everything known today. Never for a forecast of the past."""
    fixtures = current_season_fixtures(connection, competition, start_year)
    now = {"as_of": datetime.now(UTC)}
    return _tables(connection, competition, start_year, fixtures, "TRUE", now, None)


def _tables(
    connection: Connection,
    competition: str,
    start_year: int,
    fixtures: Sequence[Mapping[str, Any]],
    condition: LiteralString,
    known: dict[str, Any],
    mode: QueryMode | None,
) -> list[Table]:
    season = {"competition": competition, "start_year": start_year} | known
    tables = []
    for row in connection.execute(text(_STAGES.format(condition=condition)), season).mappings().all():
        stage = dict(row)
        scope = {"stage": stage["id"]}
        teams = connection.execute(
            text(_TEAMS.format(condition=condition)), {"season": stage["season"]} | known
        ).scalars()
        adjustments = {
            decision.team_id: decision.points
            for decision in connection.execute(text(_ADJUSTMENTS.format(condition=condition)), scope | known)
        }
        outcomes = {place.position: (place.outcome, place.next_stage) for place in connection.execute(_OUTCOMES, scope)}
        unconfirmed = {rule.rule: rule.status for rule in connection.execute(_UNCONFIRMED, scope)}
        of_stage = [fixture for fixture in fixtures if fixture["stage_id"] == stage["id"]]
        groups = _members(connection, stage, list(teams), of_stage, past=mode is not None)
        for (label, basis), members in groups.items():
            rules = _table_rules(stage, len(members), outcomes)
            of_table = [fixture for fixture in of_stage if fixture["home_team_id"] in members]
            tables.append(
                _table(
                    stage, label, basis, members, of_table, rules, adjustments, outcomes, unconfirmed,
                    known["as_of"], mode,
                )
            )  # fmt: skip
    return tables


def _members(
    connection: Connection,
    stage: Mapping[str, Any],
    teams: list[int],
    fixtures: Sequence[Mapping[str, Any]],
    *,
    past: bool,
) -> dict[tuple[str | None, GroupBasis | None], list[int]]:
    if not teams:
        return {}
    if stage["kind"] != "groups":
        return {(None, None): teams}
    stated: dict[str, list[int]] = {}
    for team_id, label in connection.execute(_STATED_GROUPS, {"stage": stage["id"]}):
        if team_id in teams:
            stated.setdefault(label, []).append(team_id)
    size, number = stage["team_count"] // stage["group_count"], stage["group_count"]
    if not stated:
        found = derived_groups(((f["home_team_id"], f["away_team_id"]) for f in fixtures), size)
        if len(found) != number and not past:
            raise StandingsError(f"The fixtures of the {stage['key']} do not show its {number} groups")
        names = {row.id: (row.country_code, row.name) for row in connection.execute(_NAMES, {"teams": teams})}
        named = {" ".join(min(names[team] for team in group)): sorted(group) for group in found}
        return {(name, GroupBasis.DERIVED): named[name] for name in sorted(named)}
    placed = [team for members in stated.values() for team in members]
    if len(stated) != number or any(len(m) != size for m in stated.values()) or len(set(placed)) < len(placed):
        raise StandingsError(f"The groups of the {stage['key']} do not fit its format")
    return {(label, GroupBasis.STATED): stated[label] for label in sorted(stated)}


def _table_rules(stage: Mapping[str, Any], teams: int, outcomes: Mapping[int, tuple[str, str | None]]) -> TableRules:
    boundaries = {place for place in range(1, teams) if outcomes.get(place) != outcomes.get(place + 1)}
    if stage["competition_kind"] == "domestic_league":
        boundaries.add(1)  # the title
    return TableRules(
        points_win=stage["points_win"],
        points_draw=stage["points_draw"],
        tiebreakers=tuple(stage["tiebreakers"]),
        head_to_head_after_all_meetings=stage["head_to_head_after_all_meetings"],
        meetings=stage["matches_per_team"] // (teams - 1),
        boundaries=frozenset(boundaries),
    )


def _table(
    stage: Mapping[str, Any],
    label: str | None,
    basis: GroupBasis | None,
    members: list[int],
    fixtures: Sequence[Mapping[str, Any]],
    rules: TableRules,
    adjustments: Mapping[int, int],
    outcomes: Mapping[int, tuple[str, str | None]],
    unconfirmed: Mapping[str, str],
    as_of: datetime,
    mode: QueryMode | None,
) -> Table:
    results, missing, awaiting = [], [], []
    for fixture in fixtures:
        if fixture["full_time_home"] is not None:
            results.append(
                Played(
                    fixture["home_team_id"],
                    fixture["away_team_id"],
                    fixture["full_time_home"],
                    fixture["full_time_away"],
                )
            )
        elif fixture["result_basis"] is ResultBasis.AWAITING_RULING:
            awaiting.append(fixture["fixture_id"])
        elif result_due(fixture["kickoff_at"], fixture["kickoff_date"], as_of):
            missing.append(fixture["fixture_id"])
    expected = len(members) * stage["matches_per_team"] // 2
    final = len(results) == expected
    rows = rank(members, results, rules, adjustments=adjustments, complete=final)
    if final:
        rows = _with_outcomes(rows, outcomes)
    status = TableStatus.INCOMPLETE if missing else TableStatus.FINAL if final else TableStatus.IN_PROGRESS
    return Table(
        stage=stage["key"],
        group=label,
        group_basis=basis,
        status=status,
        mode=mode,
        counted=len(results),
        expected=expected,
        missing=tuple(missing),
        awaiting_ruling=tuple(awaiting),
        unconfirmed_rules=dict(unconfirmed),
        rows=tuple(rows),
    )


def _with_outcomes(rows: Sequence[Row], outcomes: Mapping[int, tuple[str, str | None]]) -> list[Row]:
    """Teams on one position get its outcome only if it is the same for every place they share."""
    shared = Counter(row.position for row in rows)
    found = []
    for row in rows:
        places = range(row.position, row.position + shared[row.position])
        possible = {outcomes.get(place, (None, None)) for place in places}
        outcome, next_stage = possible.pop() if len(possible) == 1 else (None, None)
        found.append(replace(row, outcome=outcome, next_stage=next_stage))
    return found
