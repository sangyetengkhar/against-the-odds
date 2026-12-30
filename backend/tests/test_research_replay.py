"""The replay gives what the reference (app.canonical.history) gives, and never anything from the future."""

import os
import random
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from canonical_support import needs_pinned_files, pinned_files
from research_support import ARSENAL, CHELSEA_FC, EVERTON, FULHAM, LEICESTER, fill, reading
from sqlalchemy import Connection, text
from test_research_baselines import assert_same_as_the_application

from app.canonical.availability import QueryMode
from app.canonical.eligibility import Condition
from app.canonical.history import Answer, History, Query, Reason
from app.canonical.import_openfootball import import_openfootball
from app.canonical.import_wikidata import import_wikidata
from app.canonical.load_decisions import load_decisions
from app.canonical.sources import Operation
from app.canonical.wikidata import load_snapshot
from app.canonical.wikidata_review import read_review
from app.db.engine import Database
from research.dataset import Dataset, read_dataset
from research.replay import (
    AS_RECORDED,
    RESULTS_A_DAY_LATER,
    STANDARD,
    START_OF_DAY,
    TIMINGS,
    ExpiredFactsError,
    Match,
    Moment,
    Result,
    Season,
    Timing,
    replay,
)

pytestmark = pytest.mark.database

STRICT, RECONSTRUCTED = QueryMode.STRICT, QueryMode.RECONSTRUCTED
YEARS = range(2020, 2025)


@pytest.fixture
def seasons(reference: Database) -> Database:
    fill(reference)
    return reference


def data(database: Database) -> Dataset:
    with reading(database) as connection:
        return read_dataset(connection, YEARS)


def everything(history: History, match: Match, dataset: Dataset) -> list[Answer[object]]:
    """All that a model can ask about a match."""
    found: list[Answer[object]] = [
        history.meetings(match.home_team_id, match.away_team_id),
        history.season_matches(match.competition, match.start_year),
        history.points_decisions(match.competition, match.start_year),
    ]
    schedule = next(one for one in dataset.fixtures if one.id == match.fixture_id).schedules[-1]
    for team in (match.home_team_id, match.away_team_id):
        found += [
            history.team_matches(team),
            history.participation(team),
            history.manager(team),
            history.rest(
                team, schedule["kickoff_at"], schedule["kickoff_date"],
                exact=schedule["kickoff_precision"] == "time" and schedule["kickoff_at"] is not None,
            ),
        ]  # fmt: skip
    return found


def assert_same_as_reference(
    connection: Connection, dataset: Dataset, mode: QueryMode, chosen: set[str] | None = None
) -> int:
    compared = 0
    for moment in replay(dataset, AS_RECORDED, mode):
        reference = History(connection, Query(moment.cutoff, mode, Operation.TRAIN))
        for match in moment.matches:
            if chosen is None or match.ref in chosen:
                expected = everything(reference, match, dataset)
                assert everything(match.facts, match, dataset) == expected, match.ref
                compared += 1
    return compared


@pytest.mark.parametrize("mode", [RECONSTRUCTED, STRICT])
def test_the_same_answers_as_the_reference(seasons: Database, mode: QueryMode) -> None:
    with reading(seasons) as connection:
        dataset = read_dataset(connection, YEARS)
        assert assert_same_as_reference(connection, dataset, mode) == 5 * 12 + 4


def test_the_difficult_cases_are_in_the_comparison(seasons: Database) -> None:
    """Otherwise agreeing with the reference would say little."""
    dataset = data(seasons)
    conditions: Counter[Condition] = Counter()
    reasons: Counter[Reason] = Counter()
    managers = set()
    for moment in replay(dataset, AS_RECORDED):
        for match in moment.matches:
            for team in (match.home_team_id, match.away_team_id):
                past = match.facts.team_matches(team)
                reasons.update(past.reasons)
                conditions.update(one for played in past.value or () for one in played.conditions)
                manager = match.facts.manager(team).value
                managers.add(manager and manager.name)
    assert set(conditions) >= {
        Condition.DISPUTED, Condition.RULING, Condition.AWAITING_RULING, Condition.NO_RESULT, Condition.NO_CLOCK,
        Condition.CARRIED_CLOCK,
    }  # fmt: skip
    assert reasons[Reason.RESULT_MISSING]
    assert managers == {None, "Ann Smith", "Bo Jones"}


def seen(moments: Iterator[Moment]) -> list[tuple[object, ...]]:
    """Everything a replay gives, in a form that can be kept."""
    found: list[tuple[object, ...]] = []
    for moment in moments:
        answers = [
            (match, match.facts.team_matches(match.home_team_id), match.facts.team_matches(match.away_team_id),
             match.facts.participation(match.home_team_id), match.facts.manager(match.home_team_id),
             match.facts.manager(match.away_team_id))
            for match in moment.matches
        ]  # fmt: skip
        found.append((moment.cutoff, moment.seasons, moment.results, answers))
    return found


# Whatever became known at or after a moment gets another content or disappears.
CHANGE_THE_FUTURE = (
    "UPDATE fixture_results SET full_time_home = full_time_home + 3, half_time_home = NULL, half_time_away = NULL "
    "WHERE available_at >= :moment AND extra_time_home IS NULL",
    "DELETE FROM fixture_results WHERE available_at >= :moment AND extra_time_home IS NOT NULL",
    "UPDATE fixture_rulings SET home_goals = home_goals + 7 WHERE available_at >= :moment",
    "DELETE FROM appointment_versions WHERE available_at >= :moment",
    "UPDATE appointment_versions SET end_earliest = end_earliest + 400, end_latest = end_latest + 400, "
    "end_available_at = end_available_at + INTERVAL '400 days' WHERE end_available_at >= :moment",
)


@pytest.mark.parametrize("timing", [*TIMINGS.values(), AS_RECORDED], ids=lambda timing: timing.name)
def test_the_future_changes_nothing_before_it(seasons: Database, timing: Timing) -> None:
    original = seen(replay(data(seasons), timing))
    cutoffs = [moment for moment, *_ in original]
    for moment in cutoffs[4::9]:
        assert isinstance(moment, datetime)
        with seasons.connect() as connection:  # rolled back at the end
            for statement in CHANGE_THE_FUTURE:
                connection.execute(text(statement), {"moment": moment})
            changed = seen(replay(read_dataset(connection, YEARS), timing))
        until = cutoffs.index(moment) + 1
        assert changed[:until] == original[:until]
        assert changed != original or until > len(original) - 3


def test_later_seasons_change_nothing(seasons: Database) -> None:
    dataset = data(seasons)
    short = seen(replay(dataset.through(2022)))
    assert seen(replay(dataset))[: len(short)] == short


def test_simultaneous_matches_are_forecast_before_any_of_their_results(seasons: Database) -> None:
    results: dict[str, datetime] = {}
    cutoffs: dict[str, datetime] = {}
    sizes: Counter[int] = Counter()
    for moment in replay(data(seasons)):
        results |= {result.ref: moment.cutoff for result in moment.results}
        assert not {match.ref for match in moment.matches} & set(results)
        cutoffs |= {match.ref: moment.cutoff for match in moment.matches}
        sizes[len(moment.matches)] += 1
    assert sizes[2] > 25
    assert all(results[ref] > cutoffs[ref] for ref in results)
    assert len(cutoffs) == len(set(cutoffs)) == 64


def test_a_result_counts_after_its_moment_not_at_it(seasons: Database) -> None:
    dataset = data(seasons)
    first, second = sorted(
        (one for one in dataset.fixtures if one.start_year == 2020), key=lambda one: str(cutoff_of(one))
    )[1:3]
    known = first.results[0]["available_at"]

    def results(kickoff: datetime) -> set[str]:
        moved = replace(second, schedules=({**second.schedules[0], "kickoff_at": kickoff},))
        fixtures = tuple(moved if one.ref == second.ref else one for one in dataset.fixtures)
        seen_then: set[str] = set()
        for moment in replay(replace(dataset, fixtures=fixtures), AS_RECORDED):
            seen_then |= {result.ref for result in moment.results}
            if second.ref in {match.ref for match in moment.matches}:
                return seen_then
        raise AssertionError("the match was not replayed")

    assert first.ref not in results(known)
    assert first.ref in results(known + timedelta(microseconds=1))


def test_the_order_does_not_depend_on_row_numbers_or_reading_order(seasons: Database) -> None:
    dataset = data(seasons)
    shuffled = list(dataset.fixtures)
    random.Random(1).shuffle(shuffled)  # noqa: S311 - only another order

    def order(fixtures: Sequence[object]) -> list[tuple[object, ...]]:
        moments = replay(replace(dataset, fixtures=tuple(fixtures)))  # type: ignore[arg-type]
        return [
            (moment.cutoff, [one.ref for one in moment.results], sorted(one.ref for one in moment.matches))
            for moment in moments
        ]

    assert order(shuffled) == order(dataset.fixtures)
    first = list(replay(dataset))
    assert [[one.ref for one in moment.matches] for moment in first] == [
        sorted(one.ref for one in moment.matches) for moment in first
    ]


# ---- seasons and teams ----


def test_who_joined_a_season(seasons: Database) -> None:
    dataset = data(seasons)
    found: dict[int, Season] = {}
    for moment in replay(dataset):
        found |= {season.start_year: season for season in moment.seasons if season.competition == "premier-league"}

    def names(teams: frozenset[int] | None) -> set[str] | None:
        return None if teams is None else {dataset.team_refs[team] for team in teams}

    # Unknown, not "nobody", when the season before is not in the data.
    assert names(found[2020].joined) is None
    assert names(found[2021].joined) == {f"ENG {FULHAM}"}  # never seen before
    assert names(found[2022].joined) == {f"ENG {LEICESTER}"}  # back after a year
    assert names(found[2023].joined) == {f"ENG {EVERTON}"}
    assert [dataset.team_refs[team] for team in found[2023].teams] == [
        f"ENG {name}" for name in (ARSENAL, CHELSEA_FC, EVERTON, LEICESTER)
    ]


def test_strict_mode_knows_no_seasons_or_results(seasons: Database) -> None:
    moments = list(replay(data(seasons), AS_RECORDED, STRICT))
    assert len(moments) > 30
    assert not [one for moment in moments for one in (*moment.results, *moment.seasons)]


# ---- what a model learns from ----


def learned(dataset: Dataset, timing: Timing = AS_RECORDED) -> dict[str, tuple[Result, datetime]]:
    return {result.ref: (result, moment.cutoff) for moment in replay(dataset, timing) for result in moment.results}


def ref(year: int, home: str, away: str) -> str:
    return f"premier-league/{year}/regular-season/ENG {home}/ENG {away}"


def test_only_results_decided_by_play_and_not_disputed_are_learned(seasons: Database) -> None:
    dataset = data(seasons)
    found = learned(dataset)
    assert ref(2022, ARSENAL, FULHAM) not in found  # no score: not reported as 0-0
    assert ref(2023, CHELSEA_FC, EVERTON) not in found  # decided by a ruling only
    [disputed] = [one.ref for one in dataset.fixtures if one.fixed["disputed"]]
    assert disputed not in found
    # Played, and awarded months later: the score of the day was evidence then, and is not changed afterwards.
    result, _ = found[ref(2023, ARSENAL, EVERTON)]
    assert (result.home_goals, result.away_goals) == (1, 1)


def test_extra_time_is_not_part_of_the_score(seasons: Database) -> None:
    dataset = data(seasons)
    results = [one for one in learned(dataset).values() if one[0].competition == "champions-league"]
    assert [(one.home_goals, one.away_goals) for one, _ in results if "GER" in one.ref] == [(1, 1), (1, 1)]


def test_a_source_without_permission_teaches_nothing(seasons: Database) -> None:
    dataset = replace(data(seasons), allowed_sources=frozenset())
    assert learned(dataset) == {}
    for moment in replay(dataset):
        match = moment.matches[0]
        past = match.facts.team_matches(match.home_team_id)
    assert (past.value, past.reasons) == (None, (Reason.SOURCE_NOT_ALLOWED,))


def test_what_is_missing_is_not_zero(seasons: Database) -> None:
    first = next(replay(data(seasons))).matches[0]
    assert first.facts.team_matches(first.home_team_id).value in ((), None)
    kickoff = datetime(2020, 9, 19, 14, tzinfo=UTC)
    rest = first.facts.rest(first.home_team_id, kickoff, kickoff.date(), exact=True)
    assert (rest.value, rest.reasons) == (None, (Reason.NO_FACTS,))
    assert first.facts.manager(first.home_team_id).value is None


def test_facts_are_gone_when_the_replay_moves_on(seasons: Database) -> None:
    moments = replay(data(seasons))
    old = next(moments).matches[0]
    next(moments)
    with pytest.raises(ExpiredFactsError):
        old.facts.team_matches(old.home_team_id)
    with pytest.raises(NotImplementedError, match="History itself"):
        old.facts.standings("premier-league", 2020)


# ---- when ----


def test_the_timings(seasons: Database) -> None:
    dataset = data(seasons)
    amsterdam = ZoneInfo("Europe/Amsterdam")
    cup = [one for one in dataset.fixtures if one.fixed["competition"] == "champions-league"]
    second_leg = next(one for one in cup if one.ref.endswith("POR FC Porto"))
    league = next(one for one in dataset.fixtures if one.ref == ref(2023, ARSENAL, EVERTON))
    evening = second_leg.schedules[0]["kickoff_at"]
    day = datetime.combine(second_leg.schedules[0]["kickoff_date"], time(), tzinfo=ZoneInfo(second_leg.time_zone))
    assert evening.astimezone(amsterdam).hour == 21
    # One time is stated for several matches: only the day is certain.
    tick = timedelta(microseconds=1)
    assert STANDARD.cutoff(second_leg) == START_OF_DAY.cutoff(second_leg) == day + tick
    assert AS_RECORDED.cutoff(second_leg) == evening
    kickoff = league.schedules[0]["kickoff_at"]
    assert STANDARD.cutoff(league) == RESULTS_A_DAY_LATER.cutoff(league) == kickoff
    assert START_OF_DAY.cutoff(league) == (
        datetime.combine(kickoff.date(), time(), tzinfo=ZoneInfo("Europe/London")) + tick
    )
    assert STANDARD.cutoff(replace(league, schedules=())) is None


def test_later_results_are_never_used_earlier(seasons: Database) -> None:
    dataset = data(seasons)
    recorded, standard, later = (learned(dataset, one) for one in (AS_RECORDED, STANDARD, RESULTS_A_DAY_LATER))
    for name, (result, cutoff) in later.items():
        assert standard[name][0] == recorded[name][0] == result
        assert cutoff >= standard[name][1]


# ---- the real seasons ----


@needs_pinned_files
@pytest.mark.skipif("WIKIDATA_SNAPSHOT" not in os.environ, reason="needs the pinned snapshot (WIKIDATA_SNAPSHOT)")
def test_the_real_seasons_give_the_same_answers(reference: Database) -> None:
    """Every season and competition except 2025-26, whose results stay unread until the final test."""
    files, supplements = pinned_files()
    import_openfootball(reference, files, supplements=supplements, apply=True)
    load_decisions(reference, apply=True)
    review = read_review()
    snapshot = load_snapshot(Path(os.environ["WIKIDATA_SNAPSHOT"]), review.snapshot_sha256)
    import_wikidata(reference, snapshot, review, apply=True)
    with reference.transaction() as connection:
        connection.execute(text("ANALYZE"))
    with reading(reference) as connection:
        dataset = read_dataset(connection, YEARS)
        assert len(dataset.fixtures) == 9671
        chosen = choose(dataset)
        assert assert_same_as_reference(connection, dataset, RECONSTRUCTED, chosen) == len(chosen) > 360
        some = set(sorted(chosen)[::6])
        assert assert_same_as_reference(connection, dataset, STRICT, some) == len(some)
        # The original engine gets from the adapter what the application would give it, in every real match.
        # One season here; all five were compared once (docs/baseline-evaluation.md).
        asked, running = assert_same_as_the_application(dataset, [2022])
        assert asked == 1951
        assert running > 500


def choose(dataset: Dataset) -> set[str]:
    """Twelve matches of every competition and season, and the matches after each unusual one."""
    source, chosen = random.Random(20261229), set()  # noqa: S311 - a repeatable choice
    groups: dict[tuple[str, int], list[str]] = {}
    for fixture in dataset.fixtures:
        groups.setdefault((fixture.fixed["competition"], fixture.start_year), []).append(fixture.ref)
    assert len(groups) == 6 * 5
    for key in sorted(groups):
        chosen |= set(source.sample(groups[key], 12))
    in_order = sorted((one for one in dataset.fixtures if AS_RECORDED.cutoff(one)), key=lambda one: str(cutoff_of(one)))
    for number, fixture in enumerate(in_order):
        if fixture.rulings or fixture.fixed["disputed"] or not fixture.results:
            teams = {fixture.fixed["home_team_id"], fixture.fixed["away_team_id"]}
            following = (
                one.ref for one in in_order[number + 1 :]
                if teams & {one.fixed["home_team_id"], one.fixed["away_team_id"]}
            )  # fmt: skip
            chosen |= {ref for ref, _ in zip(following, range(4), strict=False)}
    return chosen


def cutoff_of(fixture: object) -> datetime | None:
    return AS_RECORDED.cutoff(fixture)  # type: ignore[arg-type]
