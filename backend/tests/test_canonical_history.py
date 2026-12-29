"""Tables and ties at a moment in the past, and the decisions that change them (protected test database).

What became known later must never change an earlier table or tie. That is tested twice: with small
seasons, by adding later facts; and with the complete import, by removing everything known after a
moment and comparing the answers.
"""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, cast

import psycopg
import pytest
from canonical_support import counts, cup_file, entry, league_file, needs_pinned_files, pinned_files, rows
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.canonical.availability import QueryMode
from app.canonical.decisions import (
    Decisions,
    MatchEvent,
    MatchEvents,
    MissingMatch,
    PointsDecision,
    Report,
    Ruling,
)
from app.canonical.fixtures import HalfTimeBasis, ResultBasis, current_season_fixtures, season_fixtures_as_of
from app.canonical.import_openfootball import import_openfootball
from app.canonical.ingestion import IngestionError
from app.canonical.load_decisions import load_decisions
from app.canonical.load_reference import SOURCE
from app.canonical.openfootball import Supplement
from app.canonical.reference import ALL_SEASONS
from app.canonical.report import check_season, write_report
from app.canonical.sources import SourcePermissionError
from app.canonical.standings import StandingsError, Table, TableStatus, current_standings, standings_as_of
from app.canonical.ties import DecidedBy, Tie, current_ties, ties_as_of
from app.canonical.training import Exclusion, training_results
from app.db.engine import Database

pytestmark = pytest.mark.database

ARSENAL, CHELSEA, EVERTON = ("ENG", "Arsenal FC"), ("ENG", "Chelsea FC"), ("ENG", "Everton FC")
PAGE = "https://example.org/decision"
LEAGUE = ("premier-league", 2024)
CUP = ("champions-league", 2023)
LATER = datetime(2030, 1, 1, tzinfo=UTC)

MATCHES = (
    entry("2024-08-17", ARSENAL[1], CHELSEA[1], {"ht": [1, 0], "ft": [2, 1]}),
    entry("2024-09-14", CHELSEA[1], EVERTON[1], [0, 0], round="Matchday 2"),
    entry("2024-10-05", EVERTON[1], ARSENAL[1], {"ht": [0, 1], "ft": [0, 2]}, round="Matchday 3"),
    entry("2024-11-02", EVERTON[1], CHELSEA[1], {"ht": [0, 1], "ft": [0, 1]}, round="Matchday 4"),
    entry("2024-12-14", CHELSEA[1], ARSENAL[1], {"ht": [3, 0], "ft": [3, 0]}, round="Matchday 5"),
    entry("2025-01-18", ARSENAL[1], EVERTON[1], {"ht": [0, 0], "ft": [1, 1]}, round="Matchday 6"),
)


AWARDED = (*MATCHES[:2], MATCHES[2] | {"score": {"ft": [0, 2]}, "status": "awarded"}, *MATCHES[3:])


def at(year: int, month: int, day: int, hour: int = 12) -> datetime:
    return datetime(year, month, day, hour, tzinfo=UTC)


def ruling(decision: str, score: tuple[int, int] | None, before: tuple[int, int] | None, on: date) -> Ruling:
    return Ruling(*LEAGUE, EVERTON, ARSENAL, decision, score, before, on, on, "League", "Test", PAGE)


def deduction(points: int, on: date) -> PointsDecision:
    return PointsDecision(*LEAGUE, ARSENAL, points, on, on, "League", "Test", PAGE)


@pytest.fixture
def small_season(reference: Database) -> Database:
    """Room for three teams that play each other twice: small enough to check by hand."""
    with reference.transaction() as connection:
        connection.execute(
            text("""
                UPDATE stages SET matches_per_team = 4, team_count = 3 WHERE key = 'regular-season' AND season_id =
                (SELECT s.id FROM seasons s JOIN competitions c ON c.id = s.competition_id
                 WHERE c.key = 'premier-league' AND s.start_year = 2024)
            """)
        )
    return reference


@pytest.fixture
def league(small_season: Database) -> Database:
    import_openfootball(small_season, [league_file(*MATCHES)], apply=True)
    return small_season


@pytest.fixture
def awarded_match(small_season: Database) -> Database:
    import_openfootball(small_season, [league_file(*AWARDED)], apply=True)
    return small_season


def names(connection: Connection) -> dict[int, str]:
    return {key: name.split()[0] for key, name in rows(connection, "SELECT id, name FROM teams")}


def table_at(database: Database, moment: datetime | None) -> tuple[Table, list[tuple[Any, ...]]]:
    """The table with (position, team, played, adjustment, points) for each row."""
    with database.connect() as connection:
        if moment is None:
            [table] = current_standings(connection, *LEAGUE)
        else:
            [table] = standings_as_of(connection, *LEAGUE, as_of=moment, mode=QueryMode.RECONSTRUCTED)
        name = names(connection)
    return table, [(row.position, name[row.team_id], row.played, row.adjustment, row.points) for row in table.rows]


# ---- a table at a moment ----


def test_a_table_uses_only_what_was_known(league: Database) -> None:
    table, found = table_at(league, at(2024, 8, 17, 16))  # during the first match
    assert (table.status, table.counted, table.expected) == (TableStatus.IN_PROGRESS, 0, 6)
    assert [row[2:] for row in found] == [(0, 0, 0)] * 3
    table, found = table_at(league, at(2024, 8, 17, 18))
    assert found == [(1, "Arsenal", 1, 0, 3), (2, "Everton", 0, 0, 0), (3, "Chelsea", 1, 0, 0)]
    assert table.mode is QueryMode.RECONSTRUCTED  # not presented as what was provably known
    table, found = table_at(league, at(2024, 12, 15))
    assert found == [(1, "Chelsea", 4, 0, 7), (2, "Arsenal", 3, 0, 6), (3, "Everton", 3, 0, 1)]
    assert {row.outcome for row in table.rows} == {None}  # no champion before the end


def test_history_imported_later_does_not_exist_in_strict_mode(league: Database) -> None:
    with league.connect() as connection:
        assert standings_as_of(connection, *LEAGUE, as_of=LATER, mode=QueryMode.STRICT) == []
        assert ties_as_of(connection, *CUP, as_of=LATER, mode=QueryMode.STRICT) == {}


def test_the_final_table_names_what_each_place_leads_to(league: Database) -> None:
    table, found = table_at(league, None)
    assert (table.status, table.mode, table.counted) == (TableStatus.FINAL, None, 6)
    assert found == [(1, "Chelsea", 4, 0, 7), (2, "Arsenal", 4, 0, 7), (3, "Everton", 4, 0, 2)]
    assert [row.goal_difference for row in table.rows] == [3, 0, -3]
    [season] = [season for season in ALL_SEASONS if (season.competition, season.start_year) == LEAGUE]
    expected = {place: outcome.outcome for outcome in season.stages[0].outcomes for place in outcome.positions}
    assert [row.outcome for row in table.rows] == [expected.get(place) for place in (1, 2, 3)]


def test_a_missing_result_makes_the_table_incomplete_from_the_day_it_was_due(league: Database) -> None:
    with league.transaction() as connection:
        connection.execute(text("DELETE FROM fixture_results WHERE id = (SELECT max(id) - 1 FROM fixture_results)"))
    assert table_at(league, at(2024, 12, 14, 10))[0].status is TableStatus.IN_PROGRESS
    table, found = table_at(league, at(2024, 12, 14, 23))
    assert table.status is TableStatus.INCOMPLETE
    assert len(table.missing) == 1
    assert [row[2] for row in found] == [2, 3, 3]
    assert table_at(league, None)[0].status is TableStatus.INCOMPLETE


def test_cancelled_matches_do_not_count(reference: Database) -> None:
    matches = [*MATCHES[:2], entry("2024-10-05", EVERTON[1], ARSENAL[1], None, status="canceled", round="Matchday 3")]
    import_openfootball(reference, [league_file(*matches)], apply=True)
    table, found = table_at(reference, None)
    assert (table.status, table.counted, len(table.missing)) == (TableStatus.INCOMPLETE, 2, 1)
    assert sorted(row[2] for row in found) == [1, 1, 2]


# ---- decisions ----


def test_points_change_from_the_day_after_the_decision(league: Database) -> None:
    decisions = Decisions(points=(deduction(-6, date(2024, 9, 20)), deduction(4, date(2024, 10, 10))))
    before = table_at(league, at(2024, 9, 20))
    assert load_decisions(league, apply=True, decisions=decisions).inserted == 2
    assert table_at(league, at(2024, 9, 20)) == before
    assert table_at(league, at(2024, 9, 21))[1][-1] == (3, "Arsenal", 1, -6, -3)
    assert ("Arsenal", 2, -2, 4) in {row[1:] for row in table_at(league, at(2024, 10, 12))[1]}
    again = load_decisions(league, apply=True, decisions=decisions)
    assert (again.inserted, again.updated, again.changes) == (0, 0, [])


def test_a_deduction_that_takes_effect_later_waits(league: Database) -> None:
    load_decisions(league, apply=True, decisions=Decisions(points=(deduction(-6, date(2024, 9, 20)),)))
    with league.transaction() as connection:
        connection.execute(text("UPDATE standings_adjustments SET effective_on = '2024-10-01'"))
    assert {row[3] for row in table_at(league, at(2024, 9, 30, 22))[1]} == {0}
    assert {row[3] for row in table_at(league, at(2024, 10, 1, 1))[1]} == {0, -6}


def test_an_awarded_result_without_a_dated_decision_is_a_gap_in_the_past(awarded_match: Database) -> None:
    table, _found = table_at(awarded_match, at(2024, 10, 21))
    assert (table.status, table.counted, len(table.missing)) == (TableStatus.INCOMPLETE, 2, 1)
    assert table_at(awarded_match, None)[0].status is TableStatus.FINAL


def test_an_awarded_match_counts_with_the_score_known_at_the_time(awarded_match: Database) -> None:
    # Played 1-1 on 5 October, awarded 0-2 on 20 October.
    on = date(2024, 10, 20)
    load_decisions(awarded_match, apply=True, decisions=Decisions(rulings=(ruling("awarded", (0, 2), (1, 1), on),)))
    assert ("Arsenal", 2, 0, 4) in {row[1:] for row in table_at(awarded_match, at(2024, 10, 6))[1]}
    assert ("Arsenal", 2, 0, 6) in {row[1:] for row in table_at(awarded_match, at(2024, 10, 21))[1]}
    with awarded_match.connect() as connection:
        found = [
            season_fixtures_as_of(connection, *LEAGUE, as_of=moment, mode=QueryMode.RECONSTRUCTED)[2]
            for moment in (at(2024, 10, 5, 9), at(2024, 10, 6), at(2024, 10, 21))
        ]
        assert [(f["outcome"], f["result_basis"], f["full_time_home"], f["full_time_away"]) for f in found] == [
            (None, None, None, None),
            ("played", ResultBasis.BEFORE_RULING, 1, 1),
            ("awarded", ResultBasis.RULING, 0, 2),
        ]
        assert {f["half_time_home"] for f in found} == {None}
        assert rows(connection, "SELECT kind, resolved_at IS NOT NULL FROM data_issues") == [("awarded", True)]


def test_an_abandoned_match_waits_for_its_decision(awarded_match: Database) -> None:
    on = date(2024, 10, 20)
    load_decisions(awarded_match, apply=True, decisions=Decisions(rulings=(ruling("confirmed", (0, 0), None, on),)))
    table, _found = table_at(awarded_match, at(2024, 10, 6))
    assert (table.status, table.counted, table.missing) == (TableStatus.IN_PROGRESS, 2, ())
    assert len(table.awaiting_ruling) == 1
    table, _found = table_at(awarded_match, at(2024, 10, 21))
    assert (table.counted, table.awaiting_ruling) == (3, ())
    with awarded_match.connect() as connection:
        abandoned = current_season_fixtures(connection, *LEAGUE)[2]
        # 0-0 by decision says nothing about half-time.
        assert (abandoned["outcome"], abandoned["half_time_basis"]) == ("confirmed", None)


def test_an_annulled_decision_counted_only_while_it_was_in_force(league: Database) -> None:
    # The match of 14 December was awarded 3-0 to Arsenal in October and played after the annulment.
    awarded = replace(ruling("awarded", (0, 3), None, date(2024, 10, 14)), home=CHELSEA, away=ARSENAL)
    annulled = replace(ruling("annulled", None, None, date(2024, 11, 20)), home=CHELSEA, away=ARSENAL)
    load_decisions(league, apply=True, decisions=Decisions(rulings=(awarded, annulled)))
    assert ("Arsenal", 2, 0, 6) in {row[1:] for row in table_at(league, at(2024, 10, 13))[1]}
    assert ("Arsenal", 3, 0, 9) in {row[1:] for row in table_at(league, at(2024, 10, 16))[1]}
    assert ("Arsenal", 2, 0, 6) in {row[1:] for row in table_at(league, at(2024, 11, 25))[1]}
    assert ("Arsenal", 3, 0, 6) in {row[1:] for row in table_at(league, at(2024, 12, 16))[1]}


def test_later_facts_never_change_an_earlier_table(league: Database) -> None:
    moments = [at(2024, 8, 16) + timedelta(days=4 * step) for step in range(20)]  # until 31 October
    before = [table_at(league, moment) for moment in moments]
    # A new final score of an old match, new decisions, and a match nobody had on the list.
    corrected = [dict(match) for match in MATCHES]
    corrected[0] |= {"score": {"ht": [0, 0], "ft": [0, 5]}}
    import_openfootball(league, [league_file(*corrected, revision="b" * 40)], apply=True)
    load_decisions(
        league,
        apply=True,
        decisions=Decisions(
            points=(deduction(-10, date(2024, 11, 1)),),
            rulings=(replace(ruling("awarded", (0, 3), (3, 0), date(2024, 12, 20)), home=CHELSEA, away=ARSENAL),),
        ),
    )
    assert [table_at(league, moment) for moment in moments] == before
    assert table_at(league, None)[1] != before[-1][1]


def test_a_decision_about_something_unknown_stops_everything(league: Database) -> None:
    good = deduction(-1, date(2024, 9, 20))
    for bad, message in (
        (replace(good, team=("ENG", "Fulham FC")), "not in the season"),
        (replace(good, start_year=2019), "not in the reference data"),
    ):
        with pytest.raises(IngestionError, match=message):
            load_decisions(league, apply=True, decisions=Decisions(points=(good, bad)))
    unknown = replace(ruling("awarded", (3, 0), None, date(2024, 9, 1)), start_year=2023)
    with pytest.raises(IngestionError, match="not in the season"):
        load_decisions(league, apply=True, decisions=Decisions(rulings=(unknown,)))
    assert counts(league)["standings_adjustments"] == 0
    # A decision that is stored but no longer listed is not deleted silently either.
    load_decisions(league, apply=True, decisions=Decisions(points=(good,)))
    with pytest.raises(IngestionError):
        load_decisions(league, apply=True, decisions=Decisions())
    assert counts(league)["standings_adjustments"] == 1


# ---- a second source ----


def supplement(*matches: dict[str, Any], supplies: int) -> tuple[Supplement, bytes]:
    file, content = league_file(*matches)
    return Supplement(replace(file, repository="second"), supplies), content


def test_a_second_file_supplies_only_what_is_missing(reference: Database) -> None:
    gap = [dict(match) for match in MATCHES]
    gap[3] = entry("2024-11-02", EVERTON[1], CHELSEA[1], {}, round="Matchday 4")
    full = list(MATCHES)
    result = import_openfootball(
        reference, [league_file(*gap)], supplements=[supplement(*full, supplies=1)], apply=True
    )
    assert result.inserted_by_table["fixture_results"] == len(full) + 1  # nothing else is stored twice
    with reference.connect() as connection:
        fixture = current_season_fixtures(connection, *LEAGUE)[3]
        assert (fixture["full_time_home"], fixture["full_time_away"], fixture["disputed"]) == (0, 1, False)
        [(resolution,)] = rows(connection, "SELECT resolution FROM data_issues WHERE kind = 'missing_score'")
        assert resolution
        # The first file's row still says that it has no result.
        assert rows(connection, "SELECT count(*) FROM fixture_results WHERE outcome = 'not_reported'") == [(1,)]
    again = import_openfootball(reference, [league_file(*gap)], supplements=[supplement(*full, supplies=1)], apply=True)
    assert (again.inserted, again.updated, again.changes) == (0, 0, [])


def test_a_second_file_that_disagrees_is_refused(reference: Database) -> None:
    files = [league_file(*MATCHES[:2], entry("2024-11-02", EVERTON[1], CHELSEA[1], {}, round="Matchday 4"))]
    full = [dict(match) for match in (*MATCHES[:2], MATCHES[3])]
    full[0] |= {"score": {"ht": [1, 0], "ft": [2, 2]}}
    with pytest.raises(IngestionError):
        import_openfootball(reference, files, supplements=[supplement(*full, supplies=1)], apply=True)
    assert counts(reference)["fixtures"] == 0


# ---- groups and ties ----

GROUPS = """\u25aa Group, Matchday 1
  Tue Sep 19 2023
    18:45  AC Milan (ITA)  v Newcastle United FC (ENG)  0-0
    18:45  BSC Young Boys (SUI)  v RB Leipzig (GER)  1-3 (1-1)
"""
FIRST_LEGS = """\u25aa Round of 16
  Tue Feb 20
    21:00  PSV (NED)  v Borussia Dortmund (GER)  1-1 (0-1)
  Wed Feb 21
    21:00  FC Porto (POR)  v Arsenal FC (ENG)  1-0 (0-0)
"""
SHOOT_OUT = "4-2 pen. 1-0 a.e.t. (1-0, 1-0)"
SECOND_LEGS = f"""  Tue Mar 12
    21:00  Arsenal FC (ENG)  v FC Porto (POR)  {SHOOT_OUT}
  Wed Mar 13
    21:00  Borussia Dortmund (GER)  v PSV (NED)  2-0 (1-0)
"""


def ties_at(database: Database, moment: datetime | None) -> dict[str, list[Tie]]:
    with database.connect() as connection:
        if moment is None:
            return current_ties(connection, *CUP)
        return ties_as_of(connection, *CUP, as_of=moment, mode=QueryMode.RECONSTRUCTED)


@pytest.fixture
def cup(reference: Database) -> Database:
    import_openfootball(reference, [cup_file(GROUPS + FIRST_LEGS + SECOND_LEGS, 2023)], apply=True)
    return reference


def test_a_tie_grows_leg_by_leg(cup: Database) -> None:
    def second_tie(moment: datetime | None) -> tuple[Any, ...]:
        tie = ties_at(cup, moment)["round-of-16"][1]
        with cup.connect() as connection:
            name = names(connection)
        winner = None if tie.winner is None else name[tie.winner]
        return name[tie.first], len(tie.legs), tie.aggregate, winner, tie.decided_by

    assert ties_at(cup, at(2024, 2, 19))["round-of-16"] == []  # not even who plays whom
    assert second_tie(at(2024, 2, 21, 20)) == ("FC", 1, None, None, None)
    assert second_tie(at(2024, 2, 22)) == ("FC", 1, (1, 0), None, None)
    assert second_tie(at(2024, 3, 12, 21)) == ("FC", 2, (1, 0), None, None)  # the second leg is on
    assert second_tie(at(2024, 3, 13)) == ("FC", 2, (1, 1), "Arsenal", DecidedBy.PENALTIES)
    assert second_tie(None) == second_tie(at(2024, 3, 13))


def test_later_legs_never_change_an_earlier_tie(reference: Database) -> None:
    first_legs = GROUPS + FIRST_LEGS
    import_openfootball(reference, [cup_file(first_legs, 2023)], apply=True)
    moments = [at(2024, 2, 19) + timedelta(hours=8 * step) for step in range(60)]  # until 9 March
    before = [ties_at(reference, moment) for moment in moments]
    file, content = cup_file(GROUPS + FIRST_LEGS + SECOND_LEGS, 2023)
    import_openfootball(reference, [(replace(file, revision="b" * 40), content)], apply=True)
    assert [ties_at(reference, moment) for moment in moments] == before


def test_groups_follow_from_the_matches_when_the_source_leaves_them_out(cup: Database) -> None:
    with cup.connect() as connection, pytest.raises(StandingsError, match="do not show its 8 groups"):
        current_standings(connection, *CUP)
    issue = "SELECT resolved_at IS NOT NULL FROM data_issues WHERE kind = 'group_not_stated'"
    load_decisions(cup, apply=True, decisions=Decisions())
    with cup.transaction() as connection:
        assert rows(connection, issue) == [(False,)]  # nothing shows them, so the note stays open
        connection.execute(text("UPDATE stages SET group_count = 2, team_count = 4 WHERE kind = 'groups'"))
    load_decisions(cup, apply=True, decisions=Decisions())
    with cup.connect() as connection:
        name = names(connection)
        found = {
            table.group: sorted((row.position, name[row.team_id], row.points) for row in table.rows)
            for table in current_standings(connection, *CUP)
        }
        # Named after the first team by country and name, whatever the ids or the order of the matches.
        assert found == {
            "ENG Newcastle United FC": [(1, "AC", 1), (1, "Newcastle", 1)],
            "GER RB Leipzig": [(1, "RB", 3), (2, "BSC", 0)],
        }
        assert rows(connection, issue) == [(True,)]


def test_groups_entered_from_a_draw_are_refused(cup: Database) -> None:
    with cup.transaction() as connection:
        connection.execute(
            text(
                "INSERT INTO stage_groups (stage_id, season_id, team_id, group_label, status, reference_url, "
                "availability, availability_basis) SELECT stage_id, season_id, home_team_id, 'A', 'official', 'x', "
                "'unknown', 'x' FROM fixtures ORDER BY id LIMIT 1"
            )
        )
    with pytest.raises(IngestionError, match="stage_groups"):
        load_decisions(cup, apply=True, decisions=Decisions())


def test_a_result_the_organiser_contradicts_is_marked_without_the_organisers_score(reference: Database) -> None:
    text_ = GROUPS + FIRST_LEGS + SECOND_LEGS.replace(SHOOT_OUT, "2-0 (1-0)")
    import_openfootball(reference, [cup_file(text_, 2023)], apply=True)
    results = "SELECT * FROM fixture_results ORDER BY id"
    with reference.connect() as connection:
        before = rows(connection, results)
    report = Report(*CUP, "round-of-16", ("ENG", "Arsenal FC"), ("POR", "FC Porto"), "Another score", PAGE,
                    "Kept open", date(2026, 12, 29))  # fmt: skip
    load_decisions(reference, apply=True, decisions=Decisions(reports=(report,)))
    tie = ties_at(reference, None)["round-of-16"][1]
    assert [(leg.disputed, leg.outcome_after_90_minutes is None) for leg in tie.legs] == [(False, False), (True, True)]
    assert (tie.aggregate, tie.decided_by) == ((1, 2), DecidedBy.NORMAL_TIME)  # still the source's version
    with reference.connect() as connection:
        assert rows(connection, results) == before
        # Our own note with a link to the report: nothing is stored as coming from the organiser.
        assert rows(
            connection,
            "SELECT i.kind, i.resolved_at, i.detail, i.decision, r.locator, d.key FROM data_issues i "
            "JOIN source_revisions r ON r.id = i.source_revision_id JOIN data_sources d ON d.id = r.source_id "
            "WHERE i.fixture_id IS NOT NULL",
        ) == [("conflict", None, "Another score", "Kept open", PAGE, SOURCE)]
        training = training_results(connection, *CUP)
    assert training.excluded == {Exclusion.DISPUTED: [tie.legs[1].fixture_id]}
    assert len(training.usable) == 5
    again = load_decisions(reference, apply=True, decisions=Decisions(reports=(report,)))
    assert (again.inserted, again.updated, again.changes) == (0, 0, [])


# ---- what may be used for training, the course of a match, and matches without a source ----


def test_only_results_decided_by_play_are_used_for_training(small_season: Database) -> None:
    unknown = entry("2025-01-18", ARSENAL[1], EVERTON[1], {}, round="Matchday 6")
    import_openfootball(small_season, [league_file(*AWARDED[:5], unknown)], apply=True)
    rulings = (ruling("awarded", (0, 2), (1, 1), date(2024, 10, 20)),)
    load_decisions(small_season, apply=True, decisions=Decisions(rulings=rulings))
    with small_season.connect() as connection:
        fixtures = current_season_fixtures(connection, *LEAGUE)
        training = training_results(connection, *LEAGUE)
    assert training.excluded == {
        Exclusion.NOT_DECIDED_BY_PLAY: [fixtures[2]["fixture_id"]],
        Exclusion.NO_RESULT: [fixtures[5]["fixture_id"]],
    }
    assert training.usable == [fixtures[index] for index in (0, 1, 3, 4)]


@pytest.mark.parametrize("decision", ["denied", "unknown"])
def test_training_needs_the_permission_of_the_source(league: Database, decision: str) -> None:
    with league.connect() as connection:
        connection.execute(
            text("UPDATE source_permissions SET decision = :decision WHERE operation = 'train'"), {"decision": decision}
        )
        with pytest.raises(SourcePermissionError, match="Not allowed to train"):
            training_results(connection, *LEAGUE)


def match_events(*events: MatchEvent) -> Decisions:
    return Decisions(events=(MatchEvents(*LEAGUE, "regular-season", EVERTON, ARSENAL, PAGE, events),))


def test_the_course_of_a_match_is_kept_beside_its_schedule(league: Database) -> None:
    before = table_at(league, None)
    decisions = match_events(
        MatchEvent("planned_kickoff", date(2024, 10, 4), time(20)),
        MatchEvent("abandoned", date(2024, 10, 4), None, "After 14 minutes"),
        MatchEvent("finished", date(2024, 10, 5)),
    )
    load_decisions(league, apply=True, decisions=decisions)
    with league.connect() as connection:
        found = rows(connection, "SELECT event, event_date, event_at, available_at FROM fixture_events ORDER BY event")
        assert found == [
            ("abandoned", date(2024, 10, 4), None, at(2024, 10, 4, 23)),  # only the day is known: from its end
            ("finished", date(2024, 10, 5), None, at(2024, 10, 5, 23)),
            ("planned_kickoff", date(2024, 10, 4), at(2024, 10, 4, 19), at(2024, 10, 4, 19)),
        ]
    assert table_at(league, None) == before
    again = load_decisions(league, apply=True, decisions=decisions)
    assert (again.inserted, again.updated) == (0, 0)
    with pytest.raises(IngestionError, match="fixture_events"):
        load_decisions(league, apply=True, decisions=Decisions())


def test_a_match_without_a_usable_source_is_recorded_as_a_gap(league: Database) -> None:
    missing = MissingMatch(*LEAGUE, "A deciding match", PAGE, "Not entered", date(2026, 12, 27))
    load_decisions(league, apply=True, decisions=Decisions(missing_matches=(missing,)))
    with league.connect() as connection:
        issue = "SELECT kind, detail, decision, resolved_at FROM data_issues"
        assert rows(connection, issue) == [("missing_match", "A deciding match", "Not entered", None)]
        assert rows(connection, "SELECT count(*) FROM fixtures") == [(len(MATCHES),)]  # and no match is invented
    again = load_decisions(league, apply=True, decisions=Decisions(missing_matches=(missing,)))
    assert (again.inserted, again.updated) == (0, 0)


# ---- the six seasons of the six competitions ----

# Known results, entered independently of the source: league champions, then the Champions League winners.
CHAMPIONS = {
    "premier-league": ["Manchester City FC", "Manchester City FC", "Manchester City FC", "Manchester City FC",
                       "Liverpool FC", "Arsenal FC"],
    "la-liga": ["Club Atl\u00e9tico de Madrid", "Real Madrid CF", "FC Barcelona", "Real Madrid CF", "FC Barcelona",
                "FC Barcelona"],
    "bundesliga": ["FC Bayern M\u00fcnchen", "FC Bayern M\u00fcnchen", "FC Bayern M\u00fcnchen",
                   "Bayer 04 Leverkusen", "FC Bayern M\u00fcnchen", "FC Bayern M\u00fcnchen"],
    "serie-a": ["FC Internazionale Milano", "AC Milan", "SSC Napoli", "FC Internazionale Milano", "SSC Napoli",
                "FC Internazionale Milano"],
    "ligue-1": ["Lille OSC", "Paris Saint-Germain FC", "Paris Saint-Germain FC", "Paris Saint-Germain FC",
                "Paris Saint-Germain FC", "Paris Saint-Germain FC"],
    "champions-league": ["Chelsea FC", "Real Madrid CF", "Manchester City FC", "Real Madrid CF",
                         "Paris Saint-Germain FC", "Paris Saint-Germain FC"],
}  # fmt: skip


@needs_pinned_files
def test_every_season_is_complete_and_no_moment_sees_the_future(reference: Database) -> None:
    files, supplements = pinned_files()
    import_openfootball(reference, files, supplements=supplements, apply=True)
    with reference.transaction() as connection:
        connection.execute(text("ANALYZE"))  # as autovacuum does soon after a real import
    load_decisions(reference, apply=True)
    again = load_decisions(reference, apply=True)
    assert (again.inserted, again.updated, again.changes) == (0, 0, [])

    with reference.connect() as connection:
        champions: dict[str, list[str]] = {}
        name = dict(rows(connection, "SELECT id, name FROM teams"))
        for season in ALL_SEASONS:
            check = check_season(connection, season.competition, season.start_year)
            assert check.problems == [], (season.competition, season.start_year)
            champions.setdefault(season.competition, []).append(name[check.champion or 0])
        assert champions == CHAMPIONS
        assert rows(connection, "SELECT kind FROM data_issues WHERE resolved_at IS NULL") == [
            *[("conflict",)] * 2,
            ("missing_match",),
        ]
        excluded: dict[Exclusion, int] = {}
        for season in ALL_SEASONS:
            training = training_results(connection, season.competition, season.start_year)
            for reason, fixtures in training.excluded.items():
                excluded[reason] = excluded.get(reason, 0) + len(fixtures)
        assert excluded == {Exclusion.DISPUTED: 2, Exclusion.NOT_DECIDED_BY_PLAY: 5}
        assert rows(connection, "SELECT count(*) FROM fixture_events") == [(0,)]
        lines: list[str] = []
        write_report(connection, lines.append)
        assert sum(line.endswith(": complete") for line in lines) == 36

    for moment in (at(2020, 12, 20), at(2021, 3, 10, 21), at(2022, 3, 20), at(2023, 1, 22), at(2023, 4, 19),
                   at(2024, 3, 13, 21), at(2025, 2, 19, 22), at(2025, 5, 24), at(2026, 1, 28, 21)):  # fmt: skip
        with reference.connect() as connection:  # rolled back at the end
            before = list(answers(connection, moment))
            assert any(table.counted for table in before if isinstance(table, Table))
            for statement in FORGET_THE_FUTURE:
                connection.execute(text(statement), {"moment": moment})
            assert list(answers(connection, moment)) == before


# A ruling also says what was public before it: that a match was abandoned, or its score on the pitch.
# So later rulings get another content instead of being removed.
FORGET_THE_FUTURE = (
    "DELETE FROM fixture_results WHERE available_at > :moment",
    "DELETE FROM fixture_schedules WHERE available_at > :moment",
    "DELETE FROM standings_adjustments WHERE available_at > :moment",
    "UPDATE fixture_rulings SET home_goals = home_goals + 7 WHERE available_at > :moment",
)


def answers(connection: Connection, moment: datetime) -> Iterator[Table | dict[str, list[Tie]]]:
    mode = QueryMode.RECONSTRUCTED
    for season in ALL_SEASONS:
        if season.starts_on <= moment.date() <= season.ends_on:
            yield from standings_as_of(connection, season.competition, season.start_year, as_of=moment, mode=mode)
            if season.competition == "champions-league":
                yield ties_as_of(connection, season.competition, season.start_year, as_of=moment, mode=mode)


def test_the_half_time_of_a_goalless_match_is_derived_and_says_so(awarded_match: Database) -> None:
    with awarded_match.connect() as connection:
        found = current_season_fixtures(connection, *LEAGUE)
    assert [(f["half_time_home"], f["half_time_basis"]) for f in found[:3]] == [
        (1, HalfTimeBasis.STATED),
        (0, HalfTimeBasis.GOALLESS_MATCH),
        (None, None),  # awarded
    ]


INVALID = [
    ("a deduction of nothing", "UPDATE standings_adjustments SET points = 0", "standings_adjustments_points_check"),
    ("published before it was decided", "UPDATE standings_adjustments SET announced_on = decided_on - 1",
     "standings_adjustments_dates_check"),
    ("two decisions on one day", "INSERT INTO standings_adjustments (season_id, stage_id, team_id, points, decided_on, "
     "effective_on, decided_by, reason, status, reference_url, availability, availability_basis) SELECT season_id, "
     "stage_id, team_id, 1, decided_on, decided_on, 'x', 'x', 'official', 'x', 'unknown', 'x' "
     "FROM standings_adjustments", "standings_adjustments_identity_key"),
    ("an unsourced status", "UPDATE standings_adjustments SET status = 'assumed'",
     "standings_adjustments_status_check"),
    ("known but undated", "UPDATE standings_adjustments SET available_at = NULL",
     "standings_adjustments_available_at_check"),
    ("a team outside the season", "UPDATE standings_adjustments SET team_id = "
     "(SELECT id FROM teams WHERE name = 'FC Barcelona')", "standings_adjustments_team_fkey"),
    ("awarded without a score", "UPDATE fixture_rulings SET home_goals = NULL, away_goals = NULL",
     "fixture_rulings_scores_check"),
    ("annulled with a score", "UPDATE fixture_rulings SET decision = 'annulled'", "fixture_rulings_scores_check"),
    ("half a score before", "UPDATE fixture_rulings SET before_home = NULL", "fixture_rulings_scores_check"),
    ("a negative score", "UPDATE fixture_rulings SET home_goals = -1", "fixture_rulings_scores_check"),
    ("an official rule without its edition", "UPDATE stage_rule_evidence SET edition = NULL WHERE status = 'official'",
     "stage_rule_evidence_official_check"),
    ("a group with a long name", "INSERT INTO stage_groups (stage_id, season_id, team_id, group_label, status, "
     "reference_url, availability, availability_basis) SELECT stage_id, season_id, home_team_id, 'Group A', "
     "'official', 'x', 'unknown', 'x' FROM fixtures LIMIT 1", "stage_groups_label_check"),
]  # fmt: skip


def test_the_database_refuses_impossible_decisions(league: Database) -> None:
    decisions = Decisions(
        points=(deduction(-6, date(2024, 9, 20)),), rulings=(ruling("awarded", (0, 2), (1, 1), date(2024, 10, 20)),)
    )
    load_decisions(league, apply=True, decisions=decisions)
    for name, statement, constraint in INVALID:
        with pytest.raises(IntegrityError) as refused, league.transaction() as connection:
            connection.execute(text(statement))
        assert cast(psycopg.errors.Error, refused.value.orig).diag.constraint_name == constraint, name


def test_the_season_check_reports_what_does_not_fit(cup: Database) -> None:
    with cup.connect() as connection:
        assert "group-stage" in " ".join(check_season(connection, *CUP).problems)
        check = check_season(connection, "premier-league", 2023)
        assert (check.problems, check.champion) == (["no matches"], None)
