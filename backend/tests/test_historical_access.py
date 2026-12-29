"""What could be known before a match (history.py), labels, dataset identity and the quality report.

The central promise is tested in both directions: facts that became public at or after a cutoff are added,
changed or removed, and every answer for that cutoff stays the same. The tests use small seasons, checked
by hand, and the complete import.
"""

import os
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from itertools import count
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import wikidata_support as wd
from canonical_support import cup_file, empty_canonical_tables, entry, league_file, needs_pinned_files, pinned_files
from sqlalchemy import Connection, text
from wikidata_support import CHELSEA, claim, person, snapshot

from app.canonical.availability import Availability, QueryMode
from app.canonical.dataset import dataset_identity, experiment_record
from app.canonical.decisions import Decisions, PointsDecision, Ruling
from app.canonical.eligibility import (
    POLICY,
    Condition,
    GroundDoubt,
    Use,
    conditions,
    ground_doubts,
    policy_document,
    policy_fingerprint,
)
from app.canonical.fixtures import ResultBasis, current_season_fixtures
from app.canonical.history import (
    Answer,
    CutoffError,
    History,
    PastMatch,
    PreMatch,
    Query,
    Reason,
    Sufficiency,
    TieState,
)
from app.canonical.import_openfootball import import_openfootball
from app.canonical.import_wikidata import import_wikidata
from app.canonical.load_decisions import load_decisions
from app.canonical.load_reference import load_reference
from app.canonical.quality import season_quality, write_quality
from app.canonical.reference import ALL_SEASONS
from app.canonical.release import read_expected
from app.canonical.sources import Operation, SourcePermissionError
from app.canonical.standings import GroupBasis, Table
from app.canonical.ties import Outcome
from app.canonical.training import Exclusion, outcome_labels
from app.canonical.venues import VenueAnswer, VenueBasis
from app.canonical.wikidata import CAPACITY, COORDINATES, HEAD_COACH, HOME_VENUE, Snapshot, load_snapshot
from app.canonical.wikidata_review import Review, read_review
from app.db.engine import Database

STRICT, RECONSTRUCTED = QueryMode.STRICT, QueryMode.RECONSTRUCTED
LEAGUE = ("premier-league", 2024)
CUP = ("champions-league", 2023)
ARSENAL, CHELSEA_FC, EVERTON = "Arsenal FC", "Chelsea FC", "Everton FC"
PAGE = "https://example.org/decision"
TICK = timedelta(microseconds=1)
THREE_HOURS = timedelta(hours=3)


def at(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


# ---- without a database ----


def fixture(**changes: Any) -> dict[str, Any]:
    played = {
        "result_basis": ResultBasis.SOURCE, "outcome": "played", "full_time_home": 1, "result_due": True,
        "disputed": False, "kickoff_date": date(2024, 9, 1), "kickoff_at": at(2024, 9, 1), "kickoff_precision": "time",
    }  # fmt: skip
    return played | changes


NO_SCORE = {"outcome": None, "result_basis": None, "full_time_home": None}
CASES: list[tuple[dict[str, Any], set[Condition], set[Use]]] = [
    ({}, set(), set(Use)),
    ({"disputed": True}, {Condition.DISPUTED}, {Use.TABLE, Use.PLAYED, Use.MATCH_DAY, Use.KICKOFF_TIME}),
    # Awarded: no evidence of how anybody plays, but it counts in the table and the team was there.
    ({"outcome": "awarded", "result_basis": ResultBasis.RULING}, {Condition.RULING},
     {Use.TABLE, Use.PLAYED, Use.MATCH_DAY, Use.KICKOFF_TIME}),
    ({"outcome": "cancelled", "full_time_home": None}, {Condition.CANCELLED}, {Use.MATCH_DAY, Use.KICKOFF_TIME}),
    (NO_SCORE | {"result_basis": ResultBasis.AWAITING_RULING}, {Condition.AWAITING_RULING},
     {Use.PLAYED, Use.MATCH_DAY, Use.KICKOFF_TIME}),
    (NO_SCORE, {Condition.NO_RESULT}, {Use.MATCH_DAY, Use.KICKOFF_TIME}),
    ({"outcome": "not_reported", "full_time_home": None}, {Condition.NO_RESULT}, {Use.MATCH_DAY, Use.KICKOFF_TIME}),
    (NO_SCORE | {"result_due": False}, {Condition.NOT_YET}, {Use.MATCH_DAY, Use.KICKOFF_TIME}),
    ({"kickoff_at": None}, {Condition.NO_CLOCK}, set(Use) - {Use.KICKOFF_TIME}),
    ({"kickoff_precision": "time_carried"}, {Condition.CARRIED_CLOCK}, set(Use) - {Use.KICKOFF_TIME}),
    ({"kickoff_at": None, "kickoff_date": None}, {Condition.NO_DATE},
     {Use.TRAINING_LABEL, Use.PAST_PERFORMANCE, Use.TABLE}),
]  # fmt: skip


@pytest.mark.parametrize(("changes", "expected", "usable"), CASES)
def test_what_a_match_may_be_used_for(changes: dict[str, Any], expected: set[Condition], usable: set[Use]) -> None:
    found = conditions(fixture(**changes))
    assert found == expected
    assert {use for use in Use if not found & POLICY[use]} == usable


def test_a_later_ruling_is_not_announced_by_the_score_before_it() -> None:
    assert conditions(fixture(result_basis=ResultBasis.BEFORE_RULING)) == set()


def test_a_changed_policy_needs_a_new_version() -> None:
    # Experiments name the policy by this fingerprint. If it changes on purpose, raise POLICY_VERSION too.
    assert policy_document()["version"] == 2
    assert policy_fingerprint() == "07a5f52ccf38f76dcc8329cd0333d6aaff8f4a59cbf23d21f8370b9916f7e8b9"


def test_a_query_needs_an_exact_moment_and_an_allowed_purpose() -> None:
    with pytest.raises(ValueError, match="time zone"):
        Query(datetime(2024, 1, 1), STRICT)
    for purpose in (Operation.DISPLAY, Operation.STORE, Operation.COLLECT):
        with pytest.raises(ValueError, match="derive"):
            Query(at(2024, 1, 1), STRICT, purpose)
    assert Query(at(2024, 1, 1, 0), STRICT).last_moment == datetime(2023, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)


# ---- small seasons ----

# Kick-offs are 15:00 in London unless stated: 14:00 UTC in summer, 15:00 in winter.
MATCHES = (
    entry("2024-08-17", ARSENAL, CHELSEA_FC, {"ht": [1, 0], "ft": [2, 1]}),
    entry("2024-09-14", CHELSEA_FC, EVERTON, [0, 0], round="Matchday 2"),
    entry("2024-10-05", EVERTON, ARSENAL, {"ht": [0, 1], "ft": [0, 2]}, round="Matchday 3"),
    entry("2024-11-02", EVERTON, CHELSEA_FC, {"ht": [0, 1], "ft": [0, 1]}, round="Matchday 4"),
    entry("2024-12-14", CHELSEA_FC, ARSENAL, {"ht": [3, 0], "ft": [3, 0]}, round="Matchday 5"),
    entry("2025-01-18", ARSENAL, EVERTON, {"ht": [0, 0], "ft": [1, 1]}, round="Matchday 6"),
)
TEAMS = {
    "clubList": {"repository": "clubs", "revision": "a" * 40},
    "teams": [
        {
            "name": name,
            "country": "ENG",
            "spellings": [{"country": "ENG", "name": name, "method": "reviewed", "evidence": "test"}],
        }
        for name in wd.CLUBS.values()
    ],
}


def give_room(database: Database) -> None:
    """Three teams that play each other twice: small enough to check by hand."""
    with database.transaction() as connection:
        connection.execute(
            text("""
                UPDATE stages SET matches_per_team = 4, team_count = 3 WHERE key = 'regular-season' AND season_id =
                (SELECT s.id FROM seasons s JOIN competitions c ON c.id = s.competition_id
                 WHERE c.key = 'premier-league' AND s.start_year = 2024)
            """)
        )


@pytest.fixture
def league(reference: Database) -> Database:
    give_room(reference)
    import_openfootball(reference, [league_file(*MATCHES)], apply=True, teams=TEAMS)
    return reference


def execute(database: Database, statement: str, **parameters: Any) -> int:
    with database.transaction() as connection:
        return connection.execute(text(statement), parameters).rowcount


def team(connection: Connection, name: str) -> int:
    return int(connection.execute(text("SELECT id FROM teams WHERE name = :name"), {"name": name}).scalar_one())


def match_id(connection: Connection, home: str, away: str) -> int:
    query = text("""
        SELECT f.id FROM fixtures f JOIN teams h ON h.id = f.home_team_id JOIN teams a ON a.id = f.away_team_id
        WHERE h.name = :home AND a.name = :away
    """)
    return int(connection.execute(query, {"home": home, "away": away}).scalar_one())


def past(
    database: Database, name: str, cutoff: datetime, mode: QueryMode = RECONSTRUCTED
) -> Answer[tuple[PastMatch, ...]]:
    with database.connect() as connection:
        return History(connection, Query(cutoff, mode)).team_matches(team(connection, name))


def scores(answer: Answer[tuple[PastMatch, ...]]) -> list[tuple[int, int] | None]:
    return [match.regular_time for match in answer.value or ()]


def before(database: Database, home: str, away: str, cutoff: datetime, mode: QueryMode = RECONSTRUCTED) -> PreMatch:
    with database.connect() as connection:
        return History(connection, Query(cutoff, mode)).pre_match(match_id(connection, home, away))


# ---- the cutoff ----


@pytest.mark.database
def test_a_result_counts_after_its_moment_not_at_it(league: Database) -> None:
    known = at(2024, 8, 17, 14) + THREE_HOURS
    for cutoff in (known - TICK, known):
        answer = past(league, ARSENAL, cutoff)
        assert (answer.status, answer.value, answer.reasons) == (
            Sufficiency.INSUFFICIENT, None, (Reason.NO_FACTS,),
        )  # fmt: skip
    answer = past(league, ARSENAL, known + TICK)
    assert scores(answer) == [(2, 1)]
    assert (answer.status, answer.sources) == (Sufficiency.SUFFICIENT, ("openfootball",))
    assert (answer.availability, answer.assumptions) == (
        Availability.RECONSTRUCTED, ("kick-off + 3 h", "start of the match day"),
    )  # fmt: skip


@pytest.mark.database
def test_the_same_moment_in_another_time_zone_gives_the_same_answers(league: Database) -> None:
    cutoff = at(2024, 12, 14, 15)
    answers = [
        before(league, CHELSEA_FC, ARSENAL, cutoff.astimezone(ZoneInfo(zone)))
        for zone in ("UTC", "Asia/Tokyo", "America/New_York")
    ]
    assert len({repr(replace(answer, query=answers[0].query)) for answer in answers}) == 1
    with league.connect() as connection:  # nor does the session's own zone matter
        connection.execute(text("SET LOCAL TIME ZONE 'Pacific/Auckland'"))
        query = Query(cutoff, RECONSTRUCTED)
        again = History(connection, query).pre_match(match_id(connection, CHELSEA_FC, ARSENAL))
    assert repr(again) == repr(answers[0])


@pytest.mark.database
def test_no_cutoff_after_the_kick_off(league: Database) -> None:
    kickoff = at(2024, 12, 14, 15)
    assert before(league, CHELSEA_FC, ARSENAL, kickoff).schedule.status is Sufficiency.SUFFICIENT
    with pytest.raises(CutoffError):
        before(league, CHELSEA_FC, ARSENAL, kickoff + TICK)
    execute(league, "UPDATE fixture_schedules SET kickoff_precision = 'date', kickoff_time = NULL, kickoff_at = NULL")
    with pytest.raises(CutoffError):  # only the day is known, so no moment of it is safe
        before(league, CHELSEA_FC, ARSENAL, at(2024, 12, 14, 9))
    before(league, CHELSEA_FC, ARSENAL, at(2024, 12, 14, 0))


@pytest.mark.database
def test_the_match_itself_is_never_part_of_its_history(league: Database) -> None:
    answer = before(league, CHELSEA_FC, ARSENAL, at(2024, 12, 14, 15))
    seen = [m.fixture_id for side in (answer.home, answer.away) for m in side.matches.value or ()]
    seen += [match.fixture_id for match in answer.meetings.value or ()]
    assert answer.fixture_id not in seen
    assert [scores(side.matches) for side in (answer.home, answer.away)] == [[(0, 1), (0, 0), (2, 1)], [(0, 2), (2, 1)]]
    assert scores(answer.meetings) == [(2, 1)]
    assert not {"outcome", "result", "label", "score"} & set(PreMatch.__dataclass_fields__)


@pytest.mark.database
def test_the_schedule_is_not_known_before_the_match_day(league: Database) -> None:
    """The source gives final dates only. Whether the match was planned for another day is not known."""
    answer = before(league, CHELSEA_FC, ARSENAL, at(2024, 12, 13))
    assert (answer.schedule.status, answer.schedule.reasons) == (Sufficiency.INSUFFICIENT, (Reason.NO_FACTS,))
    assert answer.home.rest.reasons == (Reason.NO_DATE,)
    assert scores(answer.home.matches) == [(0, 1), (0, 0), (2, 1)]  # what is past is still there


@pytest.mark.database
def test_simultaneous_matches_do_not_see_each_other(reference: Database) -> None:
    matches = [
        entry("2024-08-17", ARSENAL, CHELSEA_FC, [2, 1]),
        entry("2024-08-17", EVERTON, "Fulham FC", [0, 3]),
        entry("2024-08-24", ARSENAL, EVERTON, [4, 0], round="Matchday 2"),
        entry("2024-08-24", CHELSEA_FC, "Fulham FC", [1, 1], round="Matchday 2"),
        entry("2024-08-24", "Leicester City FC", "Southampton FC", [1, 0], round="Matchday 2", time="12:00"),
    ]
    import_openfootball(reference, [league_file(*matches)], apply=True)
    kickoff = at(2024, 8, 24, 14)
    first = before(reference, ARSENAL, EVERTON, kickoff)
    second = before(reference, CHELSEA_FC, "Fulham FC", kickoff)
    [table] = first.standings.value or ()
    assert table.counted == 2  # nor the match that began exactly three hours earlier
    execute(reference, "UPDATE fixture_results SET full_time_home = 9 WHERE available_at >= :kickoff", kickoff=kickoff)
    assert before(reference, ARSENAL, EVERTON, kickoff) == first
    assert before(reference, CHELSEA_FC, "Fulham FC", kickoff) == second
    with reference.connect() as connection:  # a moment later the earlier match counts
        [later] = History(connection, Query(kickoff + TICK, RECONSTRUCTED)).standings(*LEAGUE).value or ()
    assert later.counted == 3


# ---- strict mode ----


@pytest.mark.database
def test_strict_mode_says_that_it_has_too_little(league: Database) -> None:
    deduction = PointsDecision(*LEAGUE, ("ENG", ARSENAL), -6, date(2024, 9, 20), date(2024, 9, 20), "L", "T", PAGE)
    load_decisions(league, apply=True, decisions=Decisions(points=(deduction,)))
    answer = before(league, CHELSEA_FC, ARSENAL, at(2024, 12, 14, 15), STRICT)
    parts: Sequence[Answer[Any]] = (
        answer.schedule, answer.meetings, answer.standings, answer.ground, answer.away_team_ground,
        *(part for side in (answer.home, answer.away)
          for part in (side.matches, side.participation, side.rest, side.manager)),
    )  # fmt: skip
    assert {(part.status, part.value) for part in parts} == {(Sufficiency.INSUFFICIENT, None)}
    assert all(part.reasons for part in parts)
    # A decision has a day of publication, so strict mode has it, and says that others may be missing.
    with league.connect() as connection:
        verified = History(connection, Query(at(2024, 12, 14), STRICT)).points_decisions(*LEAGUE)
    assert verified.value is not None
    assert (verified.status, verified.reasons, verified.availability) == (
        Sufficiency.PARTIAL, (Reason.ONLY_VERIFIED,), Availability.VERIFIED,
    )  # fmt: skip
    assert [decision.points for decision in verified.value] == [-6]


@pytest.mark.database
def test_an_unknown_time_is_used_by_no_mode(league: Database) -> None:
    execute(
        league,
        "UPDATE fixture_results SET availability = 'unknown', available_at = NULL WHERE fixture_id = "
        "(SELECT min(id) FROM fixtures)",
    )
    answer = past(league, ARSENAL, at(2024, 10, 1))
    assert (answer.status, answer.reasons) == (Sufficiency.PARTIAL, (Reason.RESULT_MISSING,))
    assert scores(answer) == [None]  # a gap, not 0-0
    assert past(league, ARSENAL, at(2024, 10, 1), STRICT).status is Sufficiency.INSUFFICIENT


# ---- results that are not simply played ----


def ruled(decision: str, score: tuple[int, int] | None, pitch: tuple[int, int] | None, on: date) -> Decisions:
    teams = (("ENG", EVERTON), ("ENG", ARSENAL))
    return Decisions(rulings=(Ruling(*LEAGUE, *teams, decision, score, pitch, on, on, "League", "Test", PAGE),))


@pytest.mark.database
def test_a_ruling_changes_nothing_before_it_was_public(league: Database) -> None:
    load_decisions(league, apply=True, decisions=ruled("awarded", (0, 3), (1, 1), date(2024, 10, 20)))
    earlier = past(league, ARSENAL, at(2024, 10, 10))
    assert scores(earlier) == [(1, 1), (2, 1)]  # as played, with nothing about a ruling to come
    assert [match.conditions for match in earlier.value or ()] == [set(), set()]
    answer = past(league, ARSENAL, at(2024, 11, 1))
    assert answer.value is not None
    latest = answer.value[0]
    assert latest.regular_time == (0, 3)
    assert latest.conditions == {Condition.RULING}
    assert not latest.usable_for(Use.PAST_PERFORMANCE)
    assert latest.usable_for(Use.TABLE)
    assert latest.usable_for(Use.PLAYED)
    assert "project" in answer.sources
    execute(league, "UPDATE fixture_rulings SET away_goals = 9")
    assert past(league, ARSENAL, at(2024, 10, 10)) == earlier
    with league.connect() as connection:
        labels = outcome_labels(connection, *LEAGUE)
        label = labels[match_id(connection, EVERTON, ARSENAL)]
        assert (label.after_90_minutes, label.end_of_match, label.excluded) == (
            None, None, Exclusion.NOT_DECIDED_BY_PLAY,
        )  # fmt: skip


@pytest.mark.database
def test_an_abandoned_match_waits_without_a_score(league: Database) -> None:
    load_decisions(league, apply=True, decisions=ruled("awarded", (0, 2), None, date(2024, 10, 20)))
    answer = past(league, ARSENAL, at(2024, 10, 10))
    assert scores(answer) == [None, (2, 1)]
    assert answer.reasons == (Reason.RESULT_MISSING,)
    assert answer.value is not None
    assert answer.value[0].conditions == {Condition.AWAITING_RULING}
    with league.connect() as connection:
        standings = History(connection, Query(at(2024, 10, 10), RECONSTRUCTED)).standings(*LEAGUE)
    assert standings.reasons == (Reason.RESULT_MISSING,)


@pytest.mark.database
def test_a_disputed_score_keeps_its_date(league: Database) -> None:
    execute(
        league,
        "INSERT INTO data_issues (season_id, fixture_id, source_revision_id, kind, detail) SELECT season_id, id, "
        "(SELECT min(id) FROM source_revisions), 'conflict', 'test' FROM fixtures ORDER BY id LIMIT 1",
    )
    answer = past(league, CHELSEA_FC, at(2024, 9, 10))
    assert (answer.status, answer.reasons) == (Sufficiency.PARTIAL, (Reason.DISPUTED,))
    [match] = answer.value or ()
    assert [match.usable_for(use) for use in (Use.PAST_PERFORMANCE, Use.TRAINING_LABEL, Use.PLAYED)] == [
        False, False, True,
    ]  # fmt: skip
    rest = before(league, CHELSEA_FC, EVERTON, at(2024, 9, 14, 14)).home.rest
    assert (rest.status, rest.value and rest.value.days) == (Sufficiency.SUFFICIENT, 28)


@pytest.mark.database
def test_a_missing_result_is_neither_a_draw_nor_no_match(reference: Database) -> None:
    gap = [*MATCHES[:1], MATCHES[1] | {"score": {}}, *MATCHES[2:]]
    import_openfootball(reference, [league_file(*gap)], apply=True, teams=TEAMS)
    answer = before(reference, EVERTON, CHELSEA_FC, at(2024, 11, 2, 15))
    assert scores(answer.away.matches) == [None, (2, 1)]
    assert answer.away.matches.reasons == (Reason.RESULT_MISSING,)
    # Chelsea's last match may not have taken place: no rest is computed from the one before it instead.
    assert (answer.away.rest.value, answer.away.rest.reasons) == (None, (Reason.NOT_KNOWN_IF_PLAYED,))
    assert answer.standings.reasons == (Reason.RESULT_MISSING,)


@pytest.mark.database
def test_a_correction_is_not_known_before_it_was_seen(league: Database) -> None:
    moments = [at(2024, 8, 18), at(2024, 11, 2, 15), at(2025, 6, 1)]
    earlier = [past(league, ARSENAL, moment) for moment in moments]
    corrected = [MATCHES[0] | {"score": {"ht": [1, 0], "ft": [2, 2]}}, *MATCHES[1:]]
    file, content = league_file(*corrected)
    import_openfootball(league, [(replace(file, revision="b" * 40), content)], apply=True, teams=TEAMS)
    assert [past(league, ARSENAL, moment) for moment in moments] == earlier
    today = past(league, ARSENAL, datetime.now(UTC) + timedelta(days=1))
    assert scores(today)[-1] == (2, 2)


# ---- tables, participation, rest ----


@pytest.mark.database
def test_a_deduction_before_during_and_after(league: Database) -> None:
    decided, effective = date(2024, 9, 20), date(2024, 10, 1)
    decision = PointsDecision(*LEAGUE, ("ENG", ARSENAL), -6, decided, decided, "League", "Test", PAGE)
    load_decisions(league, apply=True, decisions=Decisions(points=(decision,)))
    execute(league, "UPDATE standings_adjustments SET effective_on = :day", day=effective)

    def arsenal(cutoff: datetime) -> tuple[int, int, int]:
        with league.connect() as connection:
            history = History(connection, Query(cutoff, RECONSTRUCTED))
            [table] = history.standings(*LEAGUE).value or ()
            [row] = [row for row in table.rows if row.team_id == team(connection, ARSENAL)]
            return len(history.points_decisions(*LEAGUE).value or ()), row.adjustment, row.points

    public = datetime.combine(decided + timedelta(days=1), time(), tzinfo=ZoneInfo("Europe/London"))
    assert arsenal(public) == (0, 0, 3)  # at the very moment: not yet
    assert arsenal(public + TICK) == (1, 0, 3)  # public, but it does not apply yet
    assert arsenal(at(2024, 10, 2)) == (1, -6, -3)
    assert arsenal(at(2024, 10, 6)) == (1, -6, 0)


@pytest.mark.database
def test_participation_and_who_is_new(reference: Database) -> None:
    earlier = [entry("2023-08-12", ARSENAL, EVERTON, [1, 0]), entry("2023-08-19", EVERTON, ARSENAL, [0, 0])]
    files = [league_file(*earlier, year=2023), league_file(*MATCHES), cup_file(FIRST_LEGS, 2023)]
    import_openfootball(reference, files, apply=True)

    def of(name: str, cutoff: datetime) -> list[tuple[Any, ...]]:
        with reference.connect() as connection:
            answer = History(connection, Query(cutoff, RECONSTRUCTED)).participation(team(connection, name))
        return [(p.competition, p.start_year, p.joined, p.stages) for p in answer.value or ()]

    cup, first = ("champions-league", 2023, None, ()), ("premier-league", 2023, None, ("regular-season",))
    assert of(ARSENAL, at(2023, 12, 1)) == [cup, first]  # that they reach the round of 16 is not known yet
    assert of(ARSENAL, at(2024, 3, 1)) == [(*cup[:3], ("round-of-16",)), first]
    # Whether a team joined is unknown, not false, when the season before is not in the data.
    assert of(CHELSEA_FC, at(2024, 9, 1)) == [("premier-league", 2024, True, ("regular-season",))]
    assert of(EVERTON, at(2024, 10, 1))[-1] == ("premier-league", 2024, False, ("regular-season",))


GROUP = """\u25aa Group A
  Tue Sep 19 2023
    18:45  PSV (NED)  v FC Porto (POR)  0-0
\u25aa Group B
  Tue Sep 19
    18:45  Borussia Dortmund (GER)  v Arsenal FC (ENG)  1-3 (1-1)
"""
FIRST_LEGS = """\u25aa Round of 16
  Tue Feb 20
    21:00  PSV (NED)  v Borussia Dortmund (GER)  1-1 (0-1)
  Wed Feb 21
    21:00  FC Porto (POR)  v Arsenal FC (ENG)  1-0 (0-0)
"""
SECOND_LEGS = """  Tue Mar 12
    21:00  Arsenal FC (ENG)  v FC Porto (POR)  4-2 pen. 1-0 a.e.t. (1-0, 1-0)
  Wed Mar 13
    21:00  Borussia Dortmund (GER)  v PSV (NED)  2-0 (1-0)
"""


@pytest.fixture
def cup(reference: Database) -> Database:
    spring = [entry("2024-02-17", ARSENAL, EVERTON, [5, 0]), entry("2024-03-09", ARSENAL, "Brentford FC", [2, 1])]
    files = [cup_file(GROUP + FIRST_LEGS + SECOND_LEGS, 2023), league_file(*spring, year=2023)]
    import_openfootball(reference, files, apply=True)
    execute(reference, "UPDATE stages SET group_count = 2, team_count = 4 WHERE kind = 'groups'")
    return reference


@pytest.mark.database
def test_rest_counts_every_competition_in_the_data(cup: Database) -> None:
    first = before(cup, "FC Porto", ARSENAL, at(2024, 2, 21, 20)).away.rest.value
    assert first is not None
    assert (first.days, first.hours) == (4, 101)  # after the league match of 17 February, 15:00
    # A kick-off time that the source states only once for several matches is not exact to the hour.
    execute(cup, "UPDATE fixture_schedules SET kickoff_precision = 'time_carried' WHERE kickoff_date = '2024-03-12'")
    second = before(cup, ARSENAL, "FC Porto", at(2024, 3, 12, 20)).home.rest
    assert second.value is not None
    assert (second.value.days, second.value.hours, second.reasons) == (3, None, (Reason.KICKOFF_IMPRECISE,))


GROUP_MATCHES = """\u25aa Group, Matchday 1
  Tue Sep 19
    18:45  PSV (NED)  v Arsenal FC (ENG)  0-4 (0-3)
    21:00  Sevilla FC (ESP)  v Racing Club de Lens (FRA)  1-1 (1-1)
    21:00  Celtic FC (SCO)  v SS Lazio (ITA)  1-0 (0-0)
    21:00  Feyenoord Rotterdam (NED)  v FC Porto (POR)  2-0 (1-0)
\u25aa Group, Matchday 2
  Tue Oct 3
    21:00  Racing Club de Lens (FRA)  v Arsenal FC (ENG)  2-1 (1-1)
    21:00  PSV (NED)  v Sevilla FC (ESP)  2-2 (0-0)
  Wed Oct 4
    21:00  Celtic FC (SCO)  v FC Porto (POR)  1-2 (1-1)
"""


@pytest.mark.database
def test_a_group_is_known_no_earlier_than_the_matches_that_show_it(reference: Database) -> None:
    import_openfootball(reference, [cup_file(GROUP_MATCHES, 2023)], apply=True)
    execute(reference, "UPDATE stages SET group_count = 2, team_count = 8 WHERE kind = 'groups'")

    def standings(moment: datetime, mode: QueryMode = RECONSTRUCTED) -> Answer[tuple[Table, ...]]:
        with reference.connect() as connection:
            return History(connection, Query(moment, mode)).standings("champions-league", 2023)

    before_it = [at(2023, 9, 19, 12), at(2023, 9, 30), at(2023, 10, 2, 21)]
    found = [standings(moment) for moment in before_it]
    assert {(answer.status, answer.reasons) for answer in found} == {
        (Sufficiency.INSUFFICIENT, (Reason.GROUPS_NOT_KNOWN,))
    }
    on_the_day = standings(at(2023, 10, 3))  # both matches of the day are known from its start, no result yet
    [table] = on_the_day.value or ()
    assert (table.group, table.group_basis, table.counted) == ("ENG Arsenal FC", GroupBasis.DERIVED, 2)
    assert on_the_day.availability is Availability.RECONSTRUCTED  # never verified
    assert on_the_day.reasons == (Reason.GROUPS_NOT_KNOWN,)  # the other group
    both = standings(at(2023, 10, 4))
    assert [one.group for one in both.value or ()] == ["ENG Arsenal FC", "ITA SS Lazio"]
    assert Reason.GROUPS_NOT_KNOWN not in both.reasons
    assert standings(at(2024, 6, 1), QueryMode.STRICT).status is Sufficiency.INSUFFICIENT
    # What comes later, or never comes, changes nothing before.
    execute(reference, "DELETE FROM fixture_results WHERE available_at >= '2023-10-03'")
    execute(reference, "DELETE FROM fixture_schedules WHERE available_at >= '2023-10-03 00:00+02'")
    assert [standings(moment) for moment in before_it] == found
    assert standings(at(2023, 10, 3)).status is Sufficiency.INSUFFICIENT


@pytest.mark.database
def test_a_tie_before_during_and_after_the_first_leg(cup: Database) -> None:
    def tie(home: str, away: str, cutoff: datetime) -> Answer[TieState]:
        with cup.connect() as connection:
            return History(connection, Query(cutoff, RECONSTRUCTED)).tie(match_id(connection, home, away))

    assert tie("FC Porto", ARSENAL, at(2024, 2, 20)).reasons == (Reason.NO_FACTS,)  # not even who meets whom
    opening = tie("FC Porto", ARSENAL, at(2024, 2, 21, 20)).value
    assert opening == TieState(1, 2, None, None, away_goals_rule=False, first_leg_id=None)
    assert tie(ARSENAL, "FC Porto", at(2024, 2, 21, 21)).reasons == (Reason.RESULT_MISSING,)  # being played
    second = tie(ARSENAL, "FC Porto", at(2024, 3, 12, 20))
    assert second.value is not None
    assert (second.value.leg, second.value.aggregate, second.value.away_goals) == (2, (0, 1), (0, 0))
    kickoff = at(2024, 3, 12, 20)
    execute(
        cup,
        "UPDATE fixture_results SET full_time_home = 7, extra_time_home = NULL, extra_time_away = NULL, "
        "penalties_home = NULL, penalties_away = NULL WHERE available_at >= :kickoff",
        kickoff=kickoff,
    )
    assert tie(ARSENAL, "FC Porto", kickoff) == second
    with cup.connect() as connection, pytest.raises(ValueError, match="knockout"):
        History(connection, Query(at(2024, 2, 17), RECONSTRUCTED)).tie(match_id(connection, ARSENAL, EVERTON))


@pytest.mark.database
def test_the_three_outcomes_of_a_match_are_separate_labels(cup: Database) -> None:
    with cup.connect() as connection:
        labels = outcome_labels(connection, *CUP)
        arsenal, porto = team(connection, ARSENAL), match_id(connection, ARSENAL, "FC Porto")
        first = labels[match_id(connection, "FC Porto", ARSENAL)]
    decided = labels[porto]
    assert (decided.after_90_minutes, decided.end_of_match, decided.qualified) == (Outcome.HOME, Outcome.HOME, arsenal)
    assert (first.after_90_minutes, first.qualified) == (Outcome.HOME, None)
    execute(cup, "UPDATE source_permissions SET decision = 'unknown' WHERE operation = 'train'")
    with cup.connect() as connection, pytest.raises(SourcePermissionError):
        outcome_labels(connection, *CUP)


# ---- managers and grounds ----

SMITH = claim("s1", "Q100", "2023-07-01", "2024-10-31")
JONES = claim("j1", "Q101", "2024-11-01")
PEOPLE = {"Q100": person("Ann Smith"), "Q101": person("Bo Jones")}


def load(database: Database, coaches: Sequence[dict[str, Any]], review: Review | None = None, **more: Any) -> None:
    data: Snapshot = snapshot({CHELSEA: list(coaches)}, PEOPLE, **more)
    import_wikidata(database, data, review or wd.review(), apply=True)


def manager(database: Database, cutoff: datetime) -> tuple[str | None, int | None, tuple[Reason, ...]]:
    with database.connect() as connection:
        answer = History(connection, Query(cutoff, RECONSTRUCTED)).manager(team(connection, CHELSEA_FC))
    if answer.value is None:
        return None, None, answer.reasons
    return answer.value.name, answer.value.tenure_days, answer.reasons


@pytest.mark.database
def test_a_manager_before_during_and_after_a_change(league: Database) -> None:
    load(league, [SMITH, JONES])
    change = at(2024, 11, 2, 0)  # the end of 1 November, when the new spell counts as known
    assert manager(league, at(2024, 10, 31)) == ("Ann Smith", 488, ())
    assert manager(league, change) == (None, None, (Reason.NO_MANAGER,))  # one has left, nobody is known yet
    assert manager(league, change + TICK) == ("Bo Jones", 1, ())
    earlier = [manager(league, moment) for moment in (at(2024, 9, 1), at(2024, 10, 31), change)]
    execute(league, "UPDATE appointment_versions SET start_latest = '2025-06-01' WHERE available_at >= :m", m=change)
    assert [manager(league, moment) for moment in (at(2024, 9, 1), at(2024, 10, 31), change)] == earlier


@pytest.mark.database
def test_a_departure_is_not_announced_early(league: Database) -> None:
    load(league, [SMITH, JONES])
    with league.connect() as connection:
        history = History(connection, Query(at(2024, 9, 1), RECONSTRUCTED))
        assert "2024, 10, 31" not in repr(history.manager(team(connection, CHELSEA_FC)))


@pytest.mark.database
def test_doubt_about_a_manager_gives_no_name(league: Database) -> None:
    load(league, [claim("s1", "Q100", "2023-07-01", "2025-03-01"), claim("j1", "Q101", "2023-07-01", "2025-06-01")])
    assert manager(league, at(2024, 12, 1)) == (None, None, (Reason.SEVERAL_MANAGERS,))
    with league.connect() as connection:
        query = Query(at(2024, 12, 1), RECONSTRUCTED)
        assert History(connection, query).manager(team(connection, EVERTON)).reasons == (Reason.NO_MANAGER,)


@pytest.mark.database
def test_a_start_known_to_the_year_gives_no_tenure(league: Database) -> None:
    load(league, [claim("s1", "Q100", "2023", "2025-03-01")])
    assert manager(league, at(2024, 12, 1)) == ("Ann Smith", None, (Reason.START_IMPRECISE,))


@pytest.mark.database
def test_a_ground_before_and_after_a_move(league: Database) -> None:
    grounds = [claim("h1", "Q12", "1990", "2024-11-30"), claim("h2", "Q14", "2024-12-01")]
    club = wd.item(CHELSEA_FC, {HOME_VENUE: grounds, HEAD_COACH: [SMITH, JONES]})
    review = wd.review(
        teams={CHELSEA: {"grounds": ["Q12", "Q14"]}},
        exceptions=[
            {"competition": "premier-league", "country": "ENG", "name": CHELSEA_FC, "seasons": [2024],
             "result": "partly", "note": "moved in December"}
        ],
    )  # fmt: skip
    load(league, [], review, items={CHELSEA: club})

    def ground(cutoff: datetime) -> str | None:
        with league.connect() as connection:
            history = History(connection, Query(cutoff, RECONSTRUCTED))
            value = history.home_ground(team(connection, CHELSEA_FC), *LEAGUE).value
        if value is None:
            return None
        assert (value.basis, value.latitude, value.capacity) == (VenueBasis.DATED, 51.5, 59000)
        return value.name

    assert ground(at(2024, 9, 1)) == "Stamford Bridge"
    assert ground(at(2024, 12, 2, 0)) is None  # the move is public only after its day
    assert ground(at(2024, 12, 2, 1)) == "New Ground"
    execute(league, "DELETE FROM team_venue_versions WHERE available_at >= '2024-12-02 00:00Z'")
    assert ground(at(2024, 9, 1)) == "Stamford Bridge"


@pytest.mark.database
def test_only_a_ground_that_wikidata_dates_itself_is_for_models(league: Database) -> None:
    revisions = count(2)

    def ground(link: dict[str, Any], result: str = "confirmed") -> Answer[Any]:
        club = wd.item(CHELSEA_FC, {HOME_VENUE: [link], HEAD_COACH: [SMITH, JONES]}, next(revisions))
        season = {"competition": "premier-league", "country": "ENG", "name": CHELSEA_FC, "seasons": [2024]}
        checked = [] if result == "confirmed" else [season | {"result": result, "note": "Another ground"}]
        with league.connect() as connection:
            for table in ("home_ground_checks", "team_venue_versions", "team_venues"):
                connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608
            connection.commit()
        load(league, [SMITH, JONES], wd.review(exceptions=checked), items={CHELSEA: club})
        with league.connect() as connection:
            query = Query(at(2024, 12, 14, 15), RECONSTRUCTED, Operation.TRAIN)
            return History(connection, query).ground(match_id(connection, CHELSEA_FC, ARSENAL))

    # The season's check confirms each of these. It neither qualifies nor disqualifies them.
    dated = ground(claim("h1", "Q12", "1990"))
    assert dated.value is not None
    assert (dated.value.name, dated.reasons, dated.sources) == ("Stamford Bridge", (), ("wikidata",))
    assert ground(claim("h2", "Q12", "1990", evidence="none")).value is not None
    # It cannot replace the date that Wikidata does not have, or a second origin.
    assert ground(claim("h3", "Q12")).reasons == (Reason.GROUND_UNDATED,)
    assert ground(claim("h4", "Q12", "1990", evidence="wikipedia")).reasons == (Reason.ORIGIN_UNCLEAR,)
    assert ground(claim("h5", "Q12", evidence="wikipedia")).reasons == (
        Reason.GROUND_UNDATED,
        Reason.ORIGIN_UNCLEAR,
    )
    # And it still shows that a statement is wrong, dated or not.
    assert ground(claim("h6", "Q12", "1990"), "contradicted").reasons == (Reason.GROUND_UNKNOWN,)


@pytest.mark.parametrize(
    ("answer", "doubts"),
    [
        (VenueAnswer(VenueBasis.MATCH, 1, True, True, "none"), ()),
        (VenueAnswer(VenueBasis.MATCH, 1, True, True, "wikipedia"), (GroundDoubt.ORIGIN,)),
        (VenueAnswer(VenueBasis.DATED, 1, dated=True), (GroundDoubt.ORIGIN,)),  # not looked up is not "none"
        (VenueAnswer(VenueBasis.SEASON_CHECK, 1, dated=True, evidence="referenced"), ()),
        (VenueAnswer(VenueBasis.SEASON_CHECK, 1), (GroundDoubt.UNDATED,)),
        (
            VenueAnswer(VenueBasis.SEASON_CHECK, 1, evidence="wikipedia"),
            (GroundDoubt.UNDATED, GroundDoubt.ORIGIN),
        ),
    ],
)
def test_what_rules_out_a_known_ground(answer: VenueAnswer, doubts: tuple[GroundDoubt, ...]) -> None:
    assert ground_doubts(answer) == doubts


@pytest.mark.database
def test_values_that_come_from_wikipedia_only_are_left_out_one_by_one(league: Database) -> None:
    place = claim("p", {"latitude": 51.5, "longitude": -0.1}, evidence="wikipedia")
    size = claim("c", 40000.0, "2001", evidence="wikipedia")
    club = wd.item(CHELSEA_FC, {HOME_VENUE: [claim("h", "Q12", "1990")], HEAD_COACH: [SMITH]})
    ground = wd.item("Stamford Bridge", {COORDINATES: [place], CAPACITY: [size]})
    load(league, [SMITH], items={CHELSEA: club, "Q12": ground})
    with league.connect() as connection:
        history = History(connection, Query(at(2024, 12, 14, 15), RECONSTRUCTED))
        answer = history.ground(match_id(connection, CHELSEA_FC, ARSENAL))
    assert answer.value is not None
    assert (answer.value.name, answer.value.latitude, answer.value.capacity) == ("Stamford Bridge", None, None)
    assert answer.status is Sufficiency.PARTIAL
    assert answer.reasons == (Reason.POSITION_LEFT_OUT, Reason.CAPACITY_LEFT_OUT)


@pytest.mark.database
def test_a_manager_whose_only_origin_is_wikipedia_is_not_for_models(league: Database) -> None:
    load(league, [SMITH, claim("j1", "Q101", "2024-11-01", evidence="wikipedia")])
    assert manager(league, at(2024, 10, 1))[0] == "Ann Smith"
    assert manager(league, at(2024, 12, 14)) == (None, None, (Reason.ORIGIN_UNCLEAR,))


@pytest.mark.database
def test_origins_that_were_not_kept_are_filled_in_and_nothing_else_changes(league: Database) -> None:
    load(league, [SMITH, JONES])

    def identity() -> str:
        with league.connect() as connection:
            return dataset_identity(connection).dataset_id

    before = identity()
    execute(league, "UPDATE venue_details SET position_evidence = NULL, opened_evidence = NULL")
    execute(league, "UPDATE venue_names SET evidence = NULL")
    execute(league, "UPDATE venue_capacities SET evidence = NULL")
    assert identity() != before  # the origin is part of the data
    load(league, [SMITH, JONES])
    assert identity() == before


@pytest.mark.database
@pytest.mark.parametrize("decision", ["denied", "unknown"])
def test_a_source_without_permission_contributes_nothing(league: Database, decision: str) -> None:
    load(league, [SMITH, JONES])
    execute(league, "UPDATE source_permissions SET decision = :d WHERE operation = 'train'", d=decision)
    with league.connect() as connection:
        history = History(connection, Query(at(2024, 12, 14, 15), RECONSTRUCTED, Operation.TRAIN))
        answer = history.pre_match(match_id(connection, CHELSEA_FC, ARSENAL))
    parts: list[Answer[Any]] = [answer.schedule, answer.meetings, answer.standings, answer.home.matches]
    parts += [answer.home.manager, answer.ground]
    assert {part.reasons for part in parts} == {(Reason.SOURCE_NOT_ALLOWED,)}
    assert answer.home.participation.value is None


# ---- which dataset it was ----


def identity(database: Database) -> str:
    with database.connect() as connection:
        return dataset_identity(connection).dataset_id


@pytest.mark.database
def test_the_same_sources_give_the_same_dataset_whatever_the_row_numbers(league: Database) -> None:
    load(league, [SMITH, JONES])
    first = identity(league)
    assert identity(league) == first
    with league.connect() as connection:
        ids = connection.execute(text("SELECT min(id) FROM fixtures")).scalar_one()
    import_openfootball(league, [league_file(*MATCHES)], apply=True, teams=TEAMS)  # a repeat is no new dataset
    assert identity(league) == first

    empty_canonical_tables(league)
    load_reference(league, apply=True)
    give_room(league)
    import_openfootball(league, [league_file(*MATCHES)], apply=True, teams=TEAMS)
    load(league, [SMITH, JONES])
    with league.connect() as connection:
        assert connection.execute(text("SELECT min(id) FROM fixtures")).scalar_one() != ids
    assert identity(league) == first


@pytest.mark.database
@pytest.mark.parametrize(
    ("statement", "part"),
    [
        ("UPDATE fixture_results SET full_time_home = 5 WHERE id = (SELECT min(id) FROM fixture_results)", "facts"),
        ("UPDATE fixture_results SET available_at = available_at + INTERVAL '1 second'", "facts"),
        ("UPDATE source_permissions SET decision = 'denied' WHERE operation = 'train'", "sources"),
        (
            "INSERT INTO data_issues (season_id, source_revision_id, kind, detail) "
            "SELECT f.season_id, r.id, 'conflict', 'x' FROM fixtures f, source_revisions r ORDER BY f.id, r.id LIMIT 1",
            "decisions",
        ),
    ],
)
def test_any_change_gives_another_dataset(league: Database, statement: str, part: str) -> None:
    with league.connect() as connection:
        first = dataset_identity(connection)
        connection.execute(text(statement))
        second = dataset_identity(connection)
    assert first.dataset_id != second.dataset_id
    assert getattr(first, part) != getattr(second, part)


@pytest.mark.database
def test_the_record_of_an_experiment(league: Database) -> None:
    with league.connect() as connection:
        found = dataset_identity(connection)
    assert [entry[0] for entry in found.manifest] == ["openfootball"]

    def record(**changes: Any) -> dict[str, Any]:
        settings: dict[str, Any] = {"mode": RECONSTRUCTED, "purpose": Operation.TRAIN, "cutoffs": "kick-off"}
        return experiment_record(found, **(settings | changes))

    first = record()
    assert record() == first
    assert (first["mode"], first["dataset"]) == ("reconstructed", found.dataset_id)
    assert "not proven" in first["times"]
    others = [record(mode=STRICT), record(purpose=Operation.DERIVE), record(cutoffs="kick-off - 1 h")]
    assert len({one["id"] for one in (first, *others)}) == 4
    with pytest.raises(ValueError, match="cutoff"):
        record(cutoffs=" ")


@pytest.mark.database
def test_the_quality_report_names_what_is_left_out(league: Database) -> None:
    load(league, [SMITH, JONES])
    load_decisions(league, apply=True, decisions=ruled("awarded", (0, 3), (1, 1), date(2024, 10, 20)))
    with league.connect() as connection:
        quality = season_quality(connection, *LEAGUE)
        reports: list[list[str]] = [[], []]
        for lines in reports:
            write_quality(connection, lines.append, sample=2)
    assert (quality.matches, quality.usable[Use.TRAINING_LABEL], quality.usable[Use.TABLE]) == (6, 5, 6)
    assert (quality.grounds, quality.grounds_for_models) == (6, 0)  # none of the links has a date
    assert reports[0] == reports[1]
    assert "  premier-league 2024 Everton FC v Arsenal FC: ruling" in reports[0]
    assert "  rulings: verified 1, reconstructed 0, unknown 0" in reports[0]
    assert not [line for line in reports[0] if "2026-12" in line]  # no time of its own


# ---- the complete import ----

# The dataset that the pinned files, the snapshot and the decisions give, in whatever database. A change of any
# of them, or of the schema, gives another one: then update app/canonical/expected_dataset.json (which a release
# compares with) and docs/historical-data-access.md.
DATASET = read_expected().dataset_id

# Everything public at or after a moment gets another content, and what can be removed is removed.
CHANGE_THE_FUTURE = (
    "UPDATE fixture_results SET full_time_home = full_time_home + 3, half_time_home = NULL, half_time_away = NULL "
    "WHERE available_at >= :moment AND extra_time_home IS NULL",
    "DELETE FROM fixture_results WHERE available_at >= :moment AND extra_time_home IS NOT NULL",
    "DELETE FROM fixture_schedules WHERE available_at >= :moment",
    "DELETE FROM standings_adjustments WHERE available_at >= :moment",
    "UPDATE fixture_rulings SET home_goals = home_goals + 7 WHERE available_at >= :moment",
    "DELETE FROM appointment_versions WHERE available_at >= :moment",
    "UPDATE appointment_versions SET end_earliest = end_earliest + 400, end_latest = end_latest + 400, "
    "end_available_at = end_available_at + INTERVAL '400 days' WHERE end_available_at >= :moment",
    "DELETE FROM team_venue_versions WHERE available_at >= :moment",
    "DELETE FROM home_ground_checks WHERE available_at >= :moment AND result <> 'contradicted'",
    "DELETE FROM venue_capacities WHERE available_at >= :moment",
    "DELETE FROM venue_names WHERE available_at >= :moment",
    "DELETE FROM fixture_venues WHERE available_at >= :moment",
)


@pytest.mark.database
@needs_pinned_files
@pytest.mark.skipif("WIKIDATA_SNAPSHOT" not in os.environ, reason="needs the pinned snapshot (WIKIDATA_SNAPSHOT)")
def test_no_answer_depends_on_what_came_after_its_cutoff(reference: Database) -> None:
    files, supplements = pinned_files()
    import_openfootball(reference, files, supplements=supplements, apply=True)
    load_decisions(reference, apply=True)
    review = read_review()
    data = load_snapshot(Path(os.environ["WIKIDATA_SNAPSHOT"]), review.snapshot_sha256)
    import_wikidata(reference, data, review, apply=True)
    with reference.transaction() as connection:
        connection.execute(text("ANALYZE"))  # as autovacuum does soon after a real import

    with reference.connect() as connection:
        fixtures = [
            fixture
            for season in ALL_SEASONS
            for fixture in current_season_fixtures(connection, season.competition, season.start_year)
        ]
        assert dataset_identity(connection).dataset_id == DATASET
    assert len(fixtures) == 11612
    fixtures.sort(key=lambda one: (one["kickoff_at"], one["fixture_id"]))

    def answers(connection: Connection, chosen: Sequence[dict[str, Any]]) -> list[PreMatch]:
        return [
            History(connection, Query(one["kickoff_at"], RECONSTRUCTED)).pre_match(one["fixture_id"]) for one in chosen
        ]

    def later(connection: Connection, chosen: Sequence[dict[str, Any]]) -> list[Answer[tuple[PastMatch, ...]]]:
        history = History(connection, Query(moment + timedelta(days=30), RECONSTRUCTED))
        return [history.team_matches(one["home_team_id"]) for one in chosen]

    # Moments when many matches start together: each group is asked about, then all that followed is changed.
    for near in (at(2020, 12, 9), at(2021, 5, 23), at(2022, 3, 19), at(2023, 2, 18), at(2023, 10, 3), at(2024, 3, 13),
                 at(2024, 12, 21), at(2025, 5, 6), at(2026, 1, 28)):  # fmt: skip
        moment = next(one["kickoff_at"] for one in fixtures if one["kickoff_at"] >= near)
        chosen = [one for one in fixtures if one["kickoff_at"] == moment][:6]
        chosen += [one for one in fixtures if one["kickoff_at"] < moment][-400::100]
        with reference.connect() as connection:  # rolled back at the end
            first = answers(connection, chosen)
            untouched = later(connection, chosen)
            assert all(one.home.participation.status is Sufficiency.SUFFICIENT for one in first)
            changed = [connection.execute(text(sql), {"moment": moment}).rowcount for sql in CHANGE_THE_FUTURE]
            assert changed[0] > 0
            assert changed[2] > 0
            assert answers(connection, chosen) == first
            assert later(connection, chosen) != untouched  # what followed did change
        with reference.connect() as connection:  # and a new session gives the same answers
            assert answers(connection, chosen) == first
