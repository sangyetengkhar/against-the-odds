"""The arithmetic of league tables and knockout ties, with the real rules of each season (no database)."""

import random
from dataclasses import replace
from itertools import permutations

import pytest

from app.canonical.reference import ALL_SEASONS
from app.canonical.standings import Played, Row, StandingsError, TableRules, derived_groups, rank
from app.canonical.ties import DecidedBy, Leg, Outcome, Score, Tie, TieRules, settle

A, B, C, D, E = 1, 2, 3, 4, 5
STAGES = {(season.competition, season.start_year): season.stages[0] for season in ALL_SEASONS}


def rules(competition: str, year: int, *boundaries: int) -> TableRules:
    stage = STAGES[competition, year]
    assert stage.tiebreakers is not None
    return TableRules(3, 1, stage.tiebreakers, bool(stage.head_to_head_after_all_meetings), 2, frozenset(boundaries))


def order(table: list[Row]) -> list[tuple[int, int]]:
    return [(row.position, row.team_id) for row in table]


def reasons(table: list[Row]) -> list[str | None]:
    return [row.undecided_by for row in table]


def level(*teams: int) -> list[Played]:
    """Each pair draws 0-0 twice."""
    return [Played(home, away, 0, 0) for home, away in permutations(teams, 2)]


# ---- tables ----


def test_a_table_counts_every_result_once() -> None:
    results = [Played(A, B, 2, 1), Played(B, C, 0, 0), Played(C, A, 3, 1)]
    table = rank([A, B, C, D], results, rules("premier-league", 2024), complete=False)
    assert table == [
        Row(1, C, played=2, won=1, drawn=1, lost=0, goals_for=3, goals_against=1, adjustment=0, points=4),
        Row(2, A, played=2, won=1, drawn=0, lost=1, goals_for=3, goals_against=4, adjustment=0, points=3),
        Row(3, B, played=2, won=0, drawn=1, lost=1, goals_for=1, goals_against=2, adjustment=0, points=1),
        Row(4, D, played=0, won=0, drawn=0, lost=0, goals_for=0, goals_against=0, adjustment=0, points=0),
    ]
    assert [row.goal_difference for row in table] == [2, -1, -1, 0]


def test_a_deduction_changes_the_points_and_nothing_else() -> None:
    results = [Played(A, B, 5, 0)]
    before = rank([A, B], results, rules("premier-league", 2023), complete=False)
    after = rank([A, B], results, rules("premier-league", 2023), adjustments={A: -4}, complete=False)
    assert [(row.team_id, row.points) for row in before] == [(A, 3), (B, 0)]
    assert [(row.team_id, row.points, row.adjustment) for row in after] == [(B, 0, 0), (A, -1, -4)]
    assert replace(after[1], position=1, points=3, adjustment=0) == before[0]


def test_the_order_of_the_results_does_not_matter() -> None:
    generator = random.Random(20261226)  # noqa: S311 - fictional results
    for (competition, year), _stage in STAGES.items():
        teams = list(range(1, 7))
        results = [
            Played(home, away, generator.randrange(3), generator.randrange(3)) for home, away in permutations(teams, 2)
        ]
        table = rank(teams, results, rules(competition, year, 1, 4), complete=True)
        generator.shuffle(results)
        generator.shuffle(teams)
        assert rank(teams, results, rules(competition, year, 1, 4), complete=True) == table
        assert sorted(row.team_id for row in table) == sorted(teams)
        assert sum(row.goal_difference for row in table) == 0
        assert [row.points for row in table] == sorted((row.points for row in table), reverse=True)


def test_teams_without_a_match_share_the_first_place() -> None:
    table = rank([B, A], [], rules("bundesliga", 2024), complete=False)
    assert (order(table), reasons(table)) == ([(1, A), (1, B)], ["only_after_all_meetings"] * 2)


# ---- tie-breakers ----


def test_premier_league_teams_share_a_place_unless_it_decides_something() -> None:
    # B beat A over the two meetings; points, goal difference and goals are equal.
    results = [Played(A, B, 0, 1), Played(B, A, 0, 0), Played(A, C, 1, 0), Played(C, B, 0, 0), Played(B, C, 0, 0),
               Played(C, A, 0, 0), Played(D, B, 1, 0), Played(B, D, 0, 0), Played(A, D, 0, 0), Played(D, A, 0, 0),
               Played(C, D, 0, 0), Played(D, C, 0, 0)]  # fmt: skip
    teams = [A, B, C, D]
    table = rank(teams, results, rules("premier-league", 2024), complete=True)
    level_pair = [row for row in table if row.team_id in (A, B)]
    assert {(row.points, row.goals_for, row.goals_against) for row in level_pair} == {(7, 1, 1)}
    assert (order(table), reasons(table)[1:3]) == ([(1, D), (2, A), (2, B), (4, C)], ["only_if_decisive"] * 2)

    relegation_between_them = rules("premier-league", 2024, 2)
    assert order(rank(teams, results, relegation_between_them, complete=True)) == [(1, D), (2, B), (3, A), (4, C)]
    # Not during the season, and not for a place that decides nothing between them.
    assert order(rank(teams, results, relegation_between_them, complete=False)) == order(table)
    assert order(rank(teams, results, rules("premier-league", 2024, 1, 3), complete=True)) == order(table)


def test_la_liga_ranks_level_teams_by_their_own_matches_first() -> None:
    # Both have 7 points. A has the better goal difference, B won their matches.
    results = [Played(A, B, 0, 1), Played(B, A, 0, 0), Played(A, C, 9, 0), Played(C, A, 0, 0), Played(B, C, 0, 0),
               Played(C, B, 1, 0), Played(A, D, 0, 0), Played(D, A, 0, 0), Played(B, D, 0, 0), Played(D, B, 0, 0),
               Played(C, D, 0, 5), Played(D, C, 0, 5)]  # fmt: skip

    def pair(competition: str) -> list[tuple[int, int]]:
        table = rank([A, B, C, D], results, rules(competition, 2024), complete=True)
        return [(row.team_id, row.points) for row in table if row.team_id in (A, B)]

    assert pair("la-liga") == [(B, 7), (A, 7)]
    assert pair("premier-league") == [(A, 7), (B, 7)]


def test_la_liga_uses_the_goal_difference_until_both_meetings_are_played() -> None:
    results = [Played(A, B, 0, 1), Played(A, C, 3, 0)]
    for complete, meeting, expected in ((False, [], [A, B]), (True, [Played(B, A, 0, 0)], [B, A])):
        both = {team: -len(meeting) for team in (A, B)}
        table = rank([A, B, C], results + meeting, rules("la-liga", 2024), adjustments=both, complete=complete)
        assert {row.points for row in table[:2]} == {3}
        assert [row.team_id for row in table[:2]] == expected


def test_three_level_teams_are_ranked_by_a_table_of_their_own() -> None:
    # Among A, B and C everybody has 6 points; goal difference in those matches: C +3, A 0, B -3.
    mutual = [Played(A, B, 1, 0), Played(B, A, 1, 0), Played(B, C, 1, 0), Played(C, B, 4, 0), Played(C, A, 1, 0),
              Played(A, C, 1, 0)]  # fmt: skip
    others = [Played(team, D, goals, 0) for team, goals in ((A, 1), (B, 9), (C, 1))]
    table = rank([A, B, C, D], mutual + others, rules("serie-a", 2021), complete=True)
    assert order(table) == [(1, C), (2, A), (3, B), (4, D)]
    # Bundesliga: B's goals against D count first.
    table = rank([A, B, C, D], mutual + others, rules("bundesliga", 2021), complete=True)
    assert [row.team_id for row in table] == [B, C, A, D]


def test_ligue_1_changed_its_criteria_in_2025() -> None:
    # Level on points, goal difference and their own matches (1-0, 0-1). A has more away goals, B more goals.
    results = [Played(A, B, 1, 0), Played(B, A, 1, 0), Played(C, A, 0, 3), Played(A, C, 0, 0), Played(B, C, 4, 1),
               Played(C, B, 0, 0)]  # fmt: skip
    for year in (2020, 2024, 2025):
        assert [row.team_id for row in rank([A, B, C], results, rules("ligue-1", year), complete=True)] == [B, A, C]
    # With equal goals the away goals decided until 2024-25; from 2025-26 the disciplinary table does.
    results[4] = Played(B, C, 3, 0)
    assert order(rank([A, B, C], results, rules("ligue-1", 2024), complete=True))[:2] == [(1, A), (2, B)]
    results.append(Played(C, B, 0, 0))
    results.append(Played(A, C, 0, 0))
    table = rank([A, B, C], results, rules("ligue-1", 2025), complete=True)
    assert [row.team_id for row in table][:1] == [A]  # one away win more
    assert reasons(table) == [None, None, None]


def test_ligue_1_used_the_later_criteria_until_both_meetings_were_played() -> None:
    results = [Played(B, A, 0, 1), Played(C, B, 0, 2), Played(A, C, 1, 2)]
    before = rank([A, B, C], results, rules("ligue-1", 2020), complete=False)
    assert {row.team_id: row.points for row in before} == {A: 3, B: 3, C: 3}
    assert [row.team_id for row in before] == [B, A, C]  # goal difference 1, 0, -1


def test_bundesliga_teams_share_a_place_until_they_have_met_twice() -> None:
    results = [Played(A, B, 1, 2), Played(A, C, 1, 0), Played(C, B, 1, 0)]
    results.append(Played(B, D, 0, 0))
    results.append(Played(A, D, 0, 0))
    table = rank([A, B, C, D], results, rules("bundesliga", 2024), complete=False)
    assert [(row.position, row.team_id, row.undecided_by) for row in table][:2] == [
        (1, A, "only_after_all_meetings"),
        (1, B, "only_after_all_meetings"),
    ]
    results += [Played(B, A, 0, 0)]
    table = rank([A, B, C, D], results, rules("bundesliga", 2024), complete=False)
    assert order(table)[:2] == [(1, B), (2, A)]


def test_serie_a_leaves_a_deciding_place_to_a_match_since_2022() -> None:
    # A and B are level on points around the last safe place. A won both meetings.
    results = [Played(A, B, 1, 0), Played(B, A, 0, 1), Played(B, C, 9, 0), Played(C, B, 0, 9), Played(A, C, 0, 1),
               Played(C, A, 1, 0)]  # fmt: skip
    old = rank([A, B, C], results, rules("serie-a", 2021, 1), complete=True)
    assert {row.points for row in old} == {6}
    assert reasons(old) == [None] * 3
    new = rank([A, B, C], results, rules("serie-a", 2022, 1), complete=True)
    # Three teams level: their own table says which two play, and ranks the third.
    assert [row.team_id for row in new] == [row.team_id for row in old]
    assert [(row.position, row.undecided_by) for row in new] == [(1, "play_off"), (1, "play_off"), (3, None)]
    # Before the season is over, nobody plays off.
    assert reasons(rank([A, B, C], results, rules("serie-a", 2022, 1), complete=False)) == [None] * 3
    # And teams level at a place that decides nothing do not either.
    assert reasons(rank([A, B, C], results, rules("serie-a", 2022), complete=True)) == [None] * 3


def test_a_champions_league_group_starts_again_with_the_teams_still_level() -> None:
    # A, B and C have 6 points and no goal difference among themselves; B scored fewer goals there.
    three = [Played(A, B, 1, 0), Played(B, A, 1, 0), Played(B, C, 1, 0), Played(C, B, 1, 0)]
    against_d = [Played(A, D, 0, 0), Played(D, A, 0, 0), Played(C, D, 0, 0), Played(D, C, 0, 0), Played(B, D, 2, 2),
                 Played(D, B, 2, 2)]  # fmt: skip
    group = rules("champions-league", 2022)
    # A and C are still level in their own two matches, and overall: only data we do not hold decides.
    table = rank([A, B, C, D], [*three, Played(A, C, 3, 2), Played(C, A, 3, 2), *against_d], group, complete=True)
    assert [(row.team_id, row.position, row.undecided_by) for row in table] == [
        (A, 1, "disciplinary"),
        (C, 1, "disciplinary"),
        (B, 3, None),
        (D, 4, None),
    ]


def test_the_away_goals_of_level_teams_counted_in_groups_until_2020() -> None:
    results = [Played(A, B, 2, 1), Played(B, A, 1, 0), Played(A, C, 0, 0), Played(C, A, 0, 0), Played(B, C, 0, 0),
               Played(C, B, 0, 0)]  # fmt: skip
    assert order(rank([A, B, C], results, rules("champions-league", 2020), complete=True))[:2] == [(1, B), (2, A)]
    after = rank([A, B, C], results, rules("champions-league", 2021), complete=True)
    # The overall away goals still separate them here, further down the list.
    assert [row.team_id for row in after][:2] == [B, A]


def test_the_league_phase_looks_at_opponents_only_when_it_is_over() -> None:
    results = [Played(A, C, 1, 0), Played(B, D, 1, 0), Played(C, D, 1, 0)]
    phase = replace(rules("champions-league", 2024), meetings=0)
    table = rank([A, B, C, D], results, phase, complete=False)
    assert [(row.position, row.undecided_by) for row in table][:2] == [(1, "only_when_complete")] * 2
    table = rank([A, B, C, D], results, phase, complete=True)
    assert order(table) == [(1, A), (2, B), (3, C), (4, D)]  # A's opponent has 3 points, B's none


def test_matches_show_a_group_only_once_they_connect_all_its_teams() -> None:
    first_day = [(A, B), (C, D)]
    assert derived_groups(first_day, 4) == []  # who else is in the group is not visible yet
    assert derived_groups([*first_day, (A, C)], 4) == [frozenset({A, B, C, D})]
    assert derived_groups([(A, C), *reversed(first_day)], 4) == [frozenset({A, B, C, D})]
    assert derived_groups([*first_day, (A, C), (11, 12)], 4) == [frozenset({A, B, C, D})]
    with pytest.raises(StandingsError, match="more teams"):
        derived_groups([*first_day, (A, C), (D, 11)], 4)


def test_an_unknown_criterion_is_an_error() -> None:
    with pytest.raises(ValueError, match="unknown tie-breaker"):
        rank([A, B], [], TableRules(3, 1, ("shirt_colour",), False, 2), complete=True)


# ---- ties ----

TWO_LEGS, AWAY_GOALS, SINGLE = TieRules(2, False), TieRules(2, True), TieRules(1, False)


def leg(
    home: int, away: int, full: Score | None = None, extra: Score | None = None, penalties: Score | None = None
) -> Leg:
    return Leg(home * 10 + away, home, away, full, extra, penalties)


def result(tie: Tie) -> tuple[tuple[int, int] | None, int | None, DecidedBy | None, str | None]:
    return tie.aggregate, tie.winner, tie.decided_by, tie.problem


def test_the_aggregate_decides() -> None:
    tie = settle([leg(A, B, (2, 1)), leg(B, A, (2, 0))], TWO_LEGS)
    assert (tie.first, tie.second) == (A, B)
    assert result(tie) == ((2, 3), B, DecidedBy.NORMAL_TIME, None)


def test_a_first_leg_decides_nothing() -> None:
    tie = settle([leg(A, B, (9, 0)), leg(B, A)], AWAY_GOALS)
    assert result(tie) == ((9, 0), None, None, None)
    assert result(settle([leg(A, B)], TWO_LEGS)) == (None, None, None, None)


def test_away_goals_counted_until_2020() -> None:
    # Porto 2-1 Juventus, Juventus 3-2 Porto after extra time (2-1 after 90 minutes).
    legs = [leg(A, B, (2, 1)), leg(B, A, (2, 1), (3, 2))]
    assert result(settle(legs, AWAY_GOALS)) == ((4, 4), A, DecidedBy.AWAY_GOALS, None)
    # A season later the same results need penalties.
    assert result(settle(legs, TWO_LEGS))[1:] == (None, None, "level after extra time, but no winner on penalties")
    shoot_out = [legs[0], leg(B, A, (2, 1), (3, 2), (4, 2))]
    assert result(settle(shoot_out, TWO_LEGS)) == ((4, 4), B, DecidedBy.PENALTIES, None)
    # After 90 minutes: 1-0 away beats 2-1 away, without extra time.
    assert result(settle([leg(A, B, (0, 1)), leg(B, A, (1, 2))], AWAY_GOALS)) == ((2, 2), A, DecidedBy.AWAY_GOALS, None)


def test_a_match_has_two_outcomes_and_the_tie_a_third() -> None:
    legs = [leg(A, B, (1, 0)), leg(B, A, (1, 0), (2, 0))]
    tie = settle(legs, TWO_LEGS)
    assert result(tie) == ((1, 2), B, DecidedBy.EXTRA_TIME, None)
    assert (legs[1].outcome_after_90_minutes, legs[1].outcome) == (Outcome.HOME, Outcome.HOME)

    final = leg(A, B, (1, 1), (1, 1), (4, 3))
    assert (final.outcome_after_90_minutes, final.outcome) == (Outcome.DRAW, Outcome.DRAW)
    assert result(settle([final], SINGLE)) == ((1, 1), A, DecidedBy.PENALTIES, None)

    won_late = leg(A, B, (0, 0), (0, 1))
    assert (won_late.outcome_after_90_minutes, won_late.outcome) == (Outcome.DRAW, Outcome.AWAY)
    assert result(settle([won_late], SINGLE)) == ((0, 1), B, DecidedBy.EXTRA_TIME, None)
    # The loser of the last match can go through.
    assert settle([leg(A, B, (3, 0)), leg(B, A, (1, 0))], TWO_LEGS).winner == A
    assert leg(A, B).outcome is None


@pytest.mark.parametrize(
    ("legs", "problem"),
    [
        ([leg(A, B, (1, 0)), leg(A, B, (1, 0))], "do not form one tie"),
        ([leg(A, B, (1, 0)), leg(B, A, (1, 0)), leg(A, B, (1, 0))], "do not form one tie"),
        ([leg(A, B, (1, 1), (2, 1)), leg(B, A, (1, 0))], "extra time before the last leg"),
        ([leg(A, B, (1, 0)), leg(B, A, (2, 0), (3, 0))], "although the tie was decided after 90"),
        ([leg(A, B, (1, 0)), leg(B, A, (1, 0))], "level after 90 minutes, but no extra time"),
        ([leg(A, B, (1, 0)), leg(B, A, (1, 0), (2, 0), (4, 2))], "although extra time decided"),
        ([leg(A, B, (1, 0)), leg(B, A, (1, 0), (1, 0))], "no winner on penalties"),
        ([leg(A, B, (1, 0)), leg(B, A, (1, 0), (1, 0), (4, 4))], "no winner on penalties"),
    ],
)
def test_contradicting_results_never_name_a_winner(legs: list[Leg], problem: str) -> None:
    tie = settle(legs, TWO_LEGS)
    assert (tie.winner, tie.decided_by) == (None, None)
    assert problem in str(tie.problem)
