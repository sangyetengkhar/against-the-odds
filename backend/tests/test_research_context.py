"""Circumstances of a match: what counts as known and what does not, on an invented calendar without a database; the
fitted weights against another optimiser and against a known truth; scores that agree with the corrected outcomes; and
the rules that keep 2024-25 closed."""

import json
import math
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from io import StringIO
from itertools import permutations, product
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from research_support import fill, reading
from scipy.optimize import minimize  # type: ignore[import-untyped]

from app.canonical.availability import Availability
from app.canonical.eligibility import Condition
from app.canonical.spells import Spell, SpellHistory, _Version, end_of
from app.canonical.ties import Outcome
from app.canonical.wikidata import DateRange
from app.db.engine import Database
from research import context as context_module
from research import contextreport, original
from research.average import Average
from research.circumstances import (
    CIRCUMSTANCES,
    FINAL_MATCHES,
    NEW_MANAGER,
    RECENT,
    RECENT_DAYS,
    Form,
    Observer,
    Standing,
    apart,
    standings,
)
from research.compare import Relations, Scored
from research.context import (
    ASSUMED,
    KNOWN,
    PENALTY_SPREAD,
    Context,
    ContextForecaster,
    corrected,
    fit_weights,
    moved_by,
)
from research.dataset import Dataset, FixtureVersions, League, read_identity
from research.elo import CUP
from research.elo import Settings as EloSettings
from research.experiment import forecast_fold, forecasts_document, read_family, read_forecast
from research.ledger import Ledger, write_list
from research.metrics import log_losses
from research.models import OUTCOMES, Forecast, Sides, Training
from research.protocol import FOLDS, protocol_fingerprint
from research.replay import RESULTS_A_DAY_LATER, STANDARD, START_OF_DAY, TIMINGS, Match, Timing, replay
from research.report import report, tables
from research.run import NotToBeConfirmedError, Workspace, compare, measure_gate, run
from research.scorelines import (
    MOST,
    conditioned_losses,
    conditioned_table,
    outcome_of,
    outcomes,
    score_losses,
    table,
)

RESEARCH = Path(context_module.__file__).parent
FAMILY, FACTORS = read_family("context"), read_family("context-factors")
LEAGUE = "a-league"
RED, BLUE, GREEN, GOLD, ABROAD, FAR = 1, 2, 3, 4, 5, 6
SEASON = date(2022, 8, 1)


# ---- an invented calendar ----


class Calendar:
    """Fixtures with the same assumptions about time as the import makes."""

    def __init__(self, *, rules: League | None = None) -> None:
        self.known_from: dict[str, datetime] = {}  # when the teams of a competition are, if not on 1 August
        self.fixtures: list[FixtureVersions] = []
        self.managers: list[_Version] = []
        self.decisions: list[dict[str, Any]] = []
        self.rules = rules or League(matches=6, points_win=3, points_draw=1, in_danger=1)
        self.teams: dict[tuple[str, int], tuple[int, ...]] = {
            (LEAGUE, 2022): (RED, BLUE, GREEN, GOLD),
            (CUP, 2022): (RED, BLUE, ABROAD, FAR),
        }

    def play(
        self, home: int, away: int, day: date, goals: tuple[int, int] | None = (1, 0), *, where: str = LEAGUE,
        stage: str = "league", hour: int = 15, year: int = 2022, outcome: str = "played", clock: str = "time",
    ) -> int:  # fmt: skip
        number, kickoff = len(self.fixtures) + 1, datetime.combine(day, time(hour), tzinfo=UTC)
        cancelled = outcome == "cancelled"
        result: dict[str, Any] = {
            "result_availability": "reconstructed", "result_known_basis": "kick-off + 3 h",
            "result_source": "openfootball", "outcome": outcome, "available_at": kickoff + timedelta(hours=3),
            **{f"{name}_{side}": None for name in ("half_time", "full_time", "extra_time", "penalties")
               for side in ("home", "away")},
        }  # fmt: skip
        if goals is not None and not cancelled:
            result |= {"full_time_home": goals[0], "full_time_away": goals[1]}
        fixed = {
            "fixture_id": number, "competition": where, "start_year": year, "stage_id": 1, "stage": stage,
            "home_team_id": home, "away_team_id": away, "disputed": False,
        }  # fmt: skip
        schedule = {
            "kickoff_at": kickoff, "kickoff_date": day, "kickoff_precision": clock, "group_label": None,
            "schedule_availability": "reconstructed", "schedule_basis": "start of the match day",
            "schedule_source": "openfootball", "available_at": datetime.combine(day, time(), tzinfo=UTC),
        }  # fmt: skip
        ref = f"{where}/{year}/{stage}/{home}/{away}/{number:04}"
        self.fixtures.append(
            FixtureVersions(ref, fixed, "UTC", (schedule,), () if goals is None and not cancelled else (result,), ())
        )
        return number

    def manage(self, team: int, start: date, *, latest: date | None = None, person: int = 1) -> None:
        number = len(self.managers) + 1
        spell = Spell(number, team, person, f"Person {person}", DateRange(start, latest or start), None,
                      "not_stated", "team", "none", {"role": "not_stated"})  # fmt: skip
        self.managers.append(
            _Version(spell, f"s{number}", True, Availability.RECONSTRUCTED, end_of(latest or start), None)
        )

    def decide(self, team: int, points: int, day: date) -> None:
        self.decisions.append(
            {"competition": LEAGUE, "start_year": 2022, "team_id": team, "stage": "league", "points": points,
             "decided_on": day, "effective_on": day, "availability": "verified", "available_at": end_of(day)}
        )  # fmt: skip

    def dataset(self) -> Dataset:
        rows = tuple(
            {"team_id": team, "competition": where, "kind": "x", "start_year": year, "availability": "reconstructed",
             "availability_basis": "first day of the season", "source": "openfootball",
             "available_at": self.known_from.get(where, datetime(year, 8, 1, tzinfo=UTC))}
            for (where, year), teams in self.teams.items() for team in teams
        )  # fmt: skip
        names = {number: f"XXX Team {number}" for number in range(1, 40)}
        return Dataset(
            tuple(sorted(self.fixtures, key=lambda one: one.ref)), rows, names, SpellHistory(self.managers),
            frozenset({"openfootball", "wikidata", "project"}), tuple(self.decisions),
            {(where, year): self.rules for where, year in self.teams if where != CUP},
        )  # fmt: skip

    def observe(self, number: int, *names: str, timing: Timing = STANDARD) -> dict[str, Sides]:
        """What is said before this match, going forward as every model does."""
        return look(self.dataset(), number, names or tuple(KNOWN), timing)[0]


def look(
    dataset: Dataset, number: int, names: Sequence[str], timing: Timing = STANDARD
) -> tuple[dict[str, Sides], Observer, Match]:
    observer = Observer(tuple(names), Form(EloSettings()), KNOWN)
    for moment in replay(dataset, timing):
        for season in moment.seasons:
            observer.start_season(season)
        for result in moment.results:
            observer.learn(result)
        for match in moment.matches:
            if match.fixture_id == number:
                return observer.observe(match), observer, match
    raise AssertionError("no such match")


def day(number: int) -> date:
    return SEASON + timedelta(days=number)


# ---- form ----


def test_form_by_hand() -> None:
    """Equal teams with 60 points for playing at home are expected to score 0.5855."""
    calendar = Calendar()
    calendar.play(RED, BLUE, day(10), (2, 0))
    calendar.play(RED, GREEN, day(17), (1, 1))
    target = calendar.play(RED, GOLD, day(24))
    at_home = 1 / (1 + 10 ** (-60 / 400))
    after_a_win = 20 * (1 - at_home)  # what Red's rating gained
    second = 1 / (1 + 10 ** (-(60 + after_a_win) / 400))
    red, gold = calendar.observe(target, "form")["form"]
    assert red == pytest.approx(((1 - at_home) + (0.5 - second)) / RECENT)  # four missing results count as expected
    assert gold == 0.0


def test_form_looks_at_the_last_six_within_120_days_before_the_day() -> None:
    form = Form(EloSettings(speed=0.0, home=0.0))  # always expects a half, so each surprise is +0.5 or -0.5
    for number in range(8):
        won = number >= 1  # the oldest was lost
        form.learn(replace(result(day(number), won=won), fixture_id=number))
    assert form.recent(RED, day(8)) == [0.5] * RECENT
    assert form.of(RED, day(8)) == 0.5
    assert form.recent(RED, day(7)) == [0.5] * 6  # without the match of the day itself
    assert form.recent(RED, day(RECENT_DAYS)) == [0.5] * RECENT
    assert len(form.recent(RED, day(RECENT_DAYS + 3))) == 5  # days 3 to 7 are left
    assert form.of(RED, day(RECENT_DAYS + 3)) == pytest.approx(5 * 0.5 / RECENT)
    assert form.recent(RED, day(500)) == []
    assert form.of(BLUE, day(8)) == -0.5


def result(when: date, *, won: bool = True, home: int = RED, away: int = BLUE) -> Any:
    from research.replay import Result

    return Result("x", 0, LEAGUE, 2022, "league", home, away, when, int(won), int(not won))


def test_form_goes_on_after_the_summer_and_results_may_arrive_out_of_order() -> None:
    form = Form(EloSettings(speed=0.0, home=0.0))
    for when in (day(20), day(3), day(11)):  # a result that was known late still belongs to its day
        form.learn(result(when, won=when != day(3)))
    assert form.recent(RED, day(21)) == [-0.5, 0.5, 0.5]
    from research.replay import Season

    form.start_season(Season(LEAGUE, 2023, (RED, BLUE), frozenset()))
    assert form.recent(RED, day(21)) == [-0.5, 0.5, 0.5]


def test_few_results_are_marked() -> None:
    calendar = Calendar()
    opponents = [BLUE, GREEN, GOLD]
    for number in range(6):
        calendar.play(RED, opponents[number % 3], day(7 * number))
        calendar.play(FAR, ABROAD, day(7 * number))
    early = calendar.play(RED, FAR, day(41))
    late = calendar.play(RED, FAR, day(44))
    for number, few in ((early, False), (late, False), (2, True)):
        _, observer, match = look(calendar.dataset(), number, ("form",))
        assert observer.few_results(match) is few


# ---- the Champions League ----


@pytest.mark.parametrize(
    ("before", "near", "week_earlier"),
    [(1, 1.0, 0.0), (3, 1.0, 0.0), (4, 1.0, 0.0), (5, 0.0, 0.0), (7, 0.0, 0.0), (8, 0.0, 1.0), (11, 0.0, 1.0),
     (12, 0.0, 0.0)],
)  # fmt: skip
def test_days_since_a_match_in_the_champions_league(before: int, near: float, week_earlier: float) -> None:
    calendar = Calendar()
    calendar.play(ABROAD, BLUE, day(30 - before), where=CUP, stage="group-stage")
    target = calendar.play(RED, BLUE, day(30))
    seen = calendar.observe(target)
    assert seen["cup-before"] == (0.0, near)
    assert seen["cup-week-earlier"] == (0.0, week_earlier)
    assert seen["cup-season"] == (1.0, 1.0)
    assert apart(seen["cup-before"]) == -near


def test_who_takes_part_is_not_known_before_the_season_of_the_champions_league() -> None:
    calendar = Calendar()
    early = calendar.play(RED, GREEN, day(20))
    calendar.play(RED, ABROAD, day(27), where=CUP, stage="group-stage")
    calendar.known_from[CUP] = datetime.combine(day(27), datetime.min.time(), UTC)
    late = calendar.play(RED, GREEN, day(30))
    assert calendar.observe(early)["cup-season"] == (None, None)
    assert calendar.observe(late)["cup-season"] == (1.0, 0.0)


def test_other_matches_say_nothing_about_the_champions_league() -> None:
    calendar = Calendar()
    calendar.play(GREEN, BLUE, day(27))  # a league match three days earlier
    calendar.play(FAR, ABROAD, day(27), where=CUP, stage="group-stage")  # of two other teams
    seen = calendar.observe(calendar.play(BLUE, GOLD, day(30)))
    assert seen["cup-before"] == (0.0, 0.0)
    assert seen["cup-season"] == (1.0, 0.0)
    assert seen["assumed-cup-after"] == (0.0, 0.0)


def test_a_match_in_the_champions_league_itself_is_not_asked() -> None:
    calendar = Calendar()
    calendar.play(ABROAD, BLUE, day(27), where=CUP, stage="group-stage")
    seen = calendar.observe(calendar.play(RED, BLUE, day(30), where=CUP, stage="group-stage"))
    assert not {"cup-before", "cup-week-earlier", "cup-season", "relegation", "assumed-cup-after"} & set(seen)
    assert "form" in seen
    assert "new-manager" in seen


def test_a_missing_result_is_not_a_free_evening() -> None:
    """Whether the match took place cannot be told, so neither can whether the team played. A cancelled one was not."""
    calendar = Calendar()
    calendar.play(ABROAD, BLUE, day(27), None, where=CUP, stage="group-stage")
    calendar.play(FAR, RED, day(27), where=CUP, stage="group-stage", outcome="cancelled")
    seen = calendar.observe(calendar.play(BLUE, RED, day(30)))
    assert seen["cup-before"] == (None, 0.0)
    assert apart(seen["cup-before"]) is None


@pytest.mark.parametrize("timing", TIMINGS.values(), ids=list(TIMINGS))
def test_the_last_champions_league_match_is_known_in_every_timing(timing: Timing) -> None:
    """Three days earlier is the least that occurs. Late in the evening, with a time stated for several matches."""
    calendar = Calendar()
    calendar.play(ABROAD, BLUE, day(27), where=CUP, stage="group-stage", hour=21, clock="time_carried")
    target = calendar.play(BLUE, RED, day(30), hour=12)
    assert calendar.observe(target, "cup-before", timing=timing)["cup-before"] == (1.0, 0.0)


# ---- the one that is assumed ----


@pytest.mark.parametrize(("after", "wanted"), [(1, 1.0), (4, 1.0), (5, 0.0), (0, 0.0)])
def test_a_champions_league_match_to_come(after: int, wanted: float) -> None:
    calendar = Calendar()
    calendar.play(ABROAD, FAR, day(9), where=CUP, stage="group-stage")
    target = calendar.play(BLUE, GREEN, day(30))
    calendar.play(RED, BLUE, day(30 + after), where=CUP, stage="round-of-16", hour=20)
    seen = calendar.observe(target)
    assert seen["assumed-cup-after"] == (wanted, 0.0)
    assert seen["cup-before"] == (0.0, 0.0)  # what has not happened yet is no part of the past


def test_who_comes_next_is_not_known_before_the_round_is_over() -> None:
    calendar = Calendar()
    calendar.play(RED, BLUE, day(20), where=CUP, stage="round-of-16")
    calendar.play(ABROAD, FAR, day(31), where=CUP, stage="round-of-16")  # still to be played
    target = calendar.play(BLUE, GREEN, day(30))
    calendar.play(BLUE, FAR, day(33), where=CUP, stage="quarter-finals")
    assert calendar.observe(target)["assumed-cup-after"] == (None, 0.0)


def test_how_a_coming_match_ends_changes_nothing() -> None:
    found = []
    for goals, clock in (((0, 5), 20), ((5, 0), 12)):
        calendar = Calendar()
        target = calendar.play(BLUE, GREEN, day(30))
        calendar.play(BLUE, FAR, day(33), goals, where=CUP, stage="round-of-16", hour=clock)
        found.append(calendar.observe(target))
    assert found[0] == found[1]


def test_only_one_module_looks_ahead() -> None:
    using = {path.name for path in RESEARCH.glob("*.py") if ".with_hindsight(" in path.read_text(encoding="utf-8")}
    assert using == {"assumed.py"}
    importing = {path.name for path in RESEARCH.glob("*.py") if "research.assumed" in path.read_text(encoding="utf-8")}
    assert importing == {"context.py"}
    assert all(name.startswith("assumed-") for name in ASSUMED)
    assert not set(ASSUMED) & set(CIRCUMSTANCES)
    # and the confirmed family has nothing of it
    assert FAMILY.variants["context"].settings == {"uses": ["form", "cup-before"]}


# ---- managers ----


def test_the_first_days_of_a_manager() -> None:
    calendar = Calendar()
    calendar.manage(RED, day(-300), person=1)
    calendar.manage(RED, day(10), person=2)
    calendar.manage(BLUE, day(-300), person=3)
    wanted = {day(10): 0.0, day(11): 1.0, day(10 + NEW_MANAGER): 1.0, day(11 + NEW_MANAGER): 0.0}
    numbers = {calendar.play(RED, BLUE, when): new for when, new in wanted.items()}
    for number, new in numbers.items():  # on the first day the change was not public yet: it counts from its end
        assert calendar.observe(number, "new-manager")["new-manager"] == (new, 0.0)


def test_a_change_to_come_is_not_seen() -> None:
    calendar = Calendar()
    calendar.manage(RED, day(-300))
    calendar.manage(BLUE, day(-300), person=2)
    target = calendar.play(RED, BLUE, day(20))
    before = calendar.observe(target)
    calendar.manage(RED, day(21), person=3)
    calendar.manage(BLUE, day(25), person=4)
    assert calendar.observe(target) == before


def test_a_gap_in_the_source_is_not_an_old_manager() -> None:
    calendar = Calendar()
    calendar.manage(RED, day(0), latest=day(27))  # only the month is stated
    target = calendar.play(RED, BLUE, day(40))  # at most 40 days: new in any case. Nobody is known at Blue
    open_, old = calendar.play(RED, BLUE, day(50)), calendar.play(RED, BLUE, day(73))
    assert calendar.observe(target)["new-manager"] == (1.0, None)
    assert apart(calendar.observe(target)["new-manager"]) is None
    assert calendar.observe(open_)["new-manager"] == (None, None)  # 23 to 50 days
    assert calendar.observe(open_)["manager-unknown"] == (1.0, 1.0)
    assert calendar.observe(old)["new-manager"] == (0.0, None)  # 46 days at least
    assert calendar.observe(old)["manager-unknown"] == (0.0, 1.0)


# ---- relegation ----


def table_before(calendar: Calendar, number: int, timing: Timing = STANDARD) -> dict[int, Standing] | None:
    _, _, match = look(calendar.dataset(), number, (), timing)
    # the facts are only good until the replay moves on, and it has not
    when = match.facts.match_day(match)
    assert when is not None
    return standings(match.facts, LEAGUE, 2022, when)


def test_a_table_by_hand() -> None:
    """Four teams, six matches each, the last one goes down."""
    calendar = Calendar()
    calendar.play(RED, BLUE, day(1), (2, 0))
    calendar.play(GREEN, GOLD, day(1), (1, 1))
    calendar.play(RED, GREEN, day(8), (0, 1))
    calendar.play(BLUE, GOLD, day(8), (0, 0))
    target = calendar.play(RED, GOLD, day(15))
    found = table_before(calendar, target)
    # Green 4, Red 3, Gold 2, Blue 1: the last safe place has 2 points
    assert found is not None
    assert {team: one.ahead for team, one in found.items()} == {GREEN: 2, RED: 1, GOLD: 0, BLUE: -1}
    assert {one.left for one in found.values()} == {4}
    assert not any(one.safe or one.lost for one in found.values())
    assert calendar.observe(target, "relegation")["relegation"] == (1.0, 1.0)


def test_simultaneous_matches_are_not_in_the_table() -> None:
    calendar = Calendar()
    calendar.play(RED, BLUE, day(1), (2, 0))
    target = calendar.play(RED, GOLD, day(8), hour=15)
    before = table_before(calendar, target)
    calendar.play(GREEN, BLUE, day(8), (9, 0), hour=15)
    calendar.play(GREEN, RED, day(8), (9, 0), hour=13)  # still going on
    assert table_before(calendar, target) == before
    calendar.play(GREEN, ABROAD, day(8), (9, 0), hour=11)  # over for more than an hour
    after = table_before(calendar, target)
    assert after != before


def test_points_are_taken_when_the_decision_is_public() -> None:
    calendar = Calendar()
    numbers = [calendar.play(RED, team, day(when), (1, 0)) for team, when in ((BLUE, 1), (GREEN, 8), (GOLD, 9))]
    calendar.decide(RED, -10, day(8))
    first, second = (table_before(calendar, number) for number in numbers[1:])
    assert first is not None
    assert second is not None
    assert first[RED].ahead == 3
    assert second[RED].ahead == 6 - 10  # six points, minus ten, and the last safe place has none


def test_a_table_with_a_missing_result_says_nothing() -> None:
    calendar = Calendar()
    calendar.play(BLUE, GREEN, day(1), None)
    target = calendar.play(RED, GOLD, day(8))
    assert table_before(calendar, target) is None
    assert calendar.observe(target, "relegation")["relegation"] == (None, None)


def test_only_the_last_eight_matches_count() -> None:
    rules = League(matches=6 + FINAL_MATCHES, points_win=3, points_draw=1, in_danger=1)
    calendar = Calendar(rules=rules)
    for number in range(5):
        calendar.play(RED, GOLD, day(number), (0, 0))
    ninth = calendar.play(RED, GOLD, day(5), (0, 0))
    eighth = calendar.play(RED, GOLD, day(6))
    assert calendar.observe(ninth, "relegation")["relegation"] == (0.0, 0.0)
    red, gold = calendar.observe(eighth, "relegation")["relegation"]
    assert (red, gold) == (0.0, 0.0)  # six points clear: more than one win
    assert Standing(left=8, ahead=3, safe=False, lost=False).in_danger
    for other in ({"left": 9}, {"ahead": 4}, {"safe": True}, {"lost": True}):
        assert not replace(Standing(8, 3, False, False), **other).in_danger


def test_what_is_called_decided_is_decided() -> None:
    """Against every way in which the rest of a small league can end."""
    source, decided = random.Random(5), 0  # noqa: S311 - a repeatable choice
    pairs = list(permutations((RED, BLUE, GREEN, GOLD), 2))
    for _ in range(30):
        order = source.sample(pairs, len(pairs))
        played, rest = order[:7], order[7:]
        calendar, points = Calendar(), dict.fromkeys((RED, BLUE, GREEN, GOLD), 0)
        for number, (home, away) in enumerate(played):
            goals = source.choice([(1, 0), (1, 0), (0, 0), (0, 1)])
            calendar.play(home, away, day(number), goals)
            count(points, home, away, goals)
        found = table_before(calendar, calendar.play(*rest[0], day(20)))
        assert found is not None
        down, up = set[int](), set[int]()  # who can end in the last place, alone or level, and who above it
        for ways in product([(1, 0), (0, 0), (0, 1)], repeat=len(rest)):
            final = dict(points)
            for (home, away), goals in zip(rest, ways, strict=True):
                count(final, home, away, goals)
            lowest = min(final.values())
            last = {team for team, number in final.items() if number == lowest}
            down |= last
            up |= {team for team in final if team not in last or len(last) > 1}
        for team, one in found.items():
            assert not (one.safe and team in down)
            assert not (one.lost and team in up)
            decided += one.safe or one.lost
    assert decided > 5


def count(points: dict[int, int], home: int, away: int, goals: tuple[int, int]) -> None:
    points[home] += 3 if goals[0] > goals[1] else int(goals[0] == goals[1])
    points[away] += 3 if goals[1] > goals[0] else int(goals[0] == goals[1])


# ---- nothing from the future ----


def busy(seed: int, *, changed_from: date | None = None) -> Calendar:
    """A whole season of eight teams with the Champions League, managers and a points decision. `changed_from`: other
    results, managers and decisions from that day on, and another calendar after it."""
    first, other = random.Random(seed), random.Random(seed + 1000)  # noqa: S311 - fictional
    calendar = Calendar(rules=League(matches=14, points_win=3, points_draw=1, in_danger=2))
    teams = tuple(range(1, 9))
    calendar.teams = {(LEAGUE, 2022): teams, (CUP, 2022): (1, 2, 3, 21, 22, 23)}
    pairs = list(permutations(teams, 2))
    first.shuffle(pairs)

    def goals(when: date) -> tuple[int, int]:
        usual, unusual = (first.randrange(4), first.randrange(3)), (other.randrange(4), other.randrange(5))
        return unusual if changed_from is not None and when >= changed_from else usual

    for number, (home, away) in enumerate(pairs):
        when = day(4 * number)
        calendar.play(home, away, when, goals(when), hour=15 + number % 3)
        if number % 5 == 0:
            cup = when - timedelta(days=3)
            moved = timedelta(days=2 if changed_from is not None and cup > changed_from else 0)
            calendar.play(1 + number % 3, 21 + number % 3, cup + moved, goals(cup), where=CUP, stage="group-stage")
    for team in teams:
        calendar.manage(team, day(-200), person=team)
        change = day(20 * team)
        if changed_from is None or change < changed_from:
            calendar.manage(team, change, person=team + 50)
    if changed_from is None or day(60) < changed_from:
        calendar.decide(3, -4, day(60))
    if changed_from is not None:
        calendar.decide(1, -9, changed_from)
        calendar.manage(5, changed_from, person=99)
    return calendar


def everything(calendar: Calendar, timing: Timing, names: Sequence[str]) -> dict[int, tuple[date, dict[str, Sides]]]:
    observer, found = Observer(tuple(names), Form(EloSettings()), KNOWN), {}
    for moment in replay(calendar.dataset(), timing):
        for season in moment.seasons:
            observer.start_season(season)
        for one in moment.results:
            observer.learn(one)
        for match in moment.matches:
            when = match.facts.match_day(match)
            assert when is not None
            found[match.fixture_id] = (when, observer.observe(match))
    return found


@pytest.mark.parametrize("timing", TIMINGS.values(), ids=list(TIMINGS))
def test_changing_the_future_changes_nothing_before_it(timing: Timing) -> None:
    """Results, dates, managers and decisions of a day and of all later ones. For everything but the assumed one."""
    usual = everything(busy(3), timing, list(CIRCUMSTANCES))
    differs = 0
    for cut in (day(40), day(100), day(170)):
        tampered = everything(busy(3, changed_from=cut), timing, list(CIRCUMSTANCES))
        for number, (when, seen) in usual.items():
            if when <= cut and tampered[number][0] <= cut:
                assert tampered[number][1] == seen, (cut, number)
            else:
                differs += tampered[number][1] != seen
    assert differs > 50  # the test would notice


def test_the_invented_season_has_everything() -> None:
    seen = everything(busy(3), STANDARD, list(KNOWN)).values()
    for name in KNOWN:
        values = {apart(one.get(name)) for _, one in seen}
        assert values & {1.0, -1.0} or name in ("form", "manager-unknown"), name


# ---- the correction ----


def test_a_shift_moves_the_odds_of_home_against_away_only() -> None:
    given = np.array([[0.5, 0.3, 0.2], [0.1, 0.2, 0.7], [0.98, 0.015, 0.005]])
    shifts = np.array([0.4, -0.7, 3.0])
    found = corrected(given, shifts)
    assert found.sum(axis=1) == pytest.approx(1, abs=1e-15)
    odds = np.log(found[:, 0] / found[:, 2]) - np.log(given[:, 0] / given[:, 2])
    assert odds == pytest.approx(shifts)
    assert (found[:, 0] * found[:, 2] / found[:, 1] ** 2) == pytest.approx(given[:, 0] * given[:, 2] / given[:, 1] ** 2)
    assert corrected(given, np.zeros(3)) == pytest.approx(given, abs=1e-15)
    assert corrected(given[:, ::-1], -shifts)[:, ::-1] == pytest.approx(found)  # home and away are treated alike
    assert corrected(np.array([[1e-12, 1e-12, 1 - 2e-12]]), np.array([5.0])).min() > 0
    assert moved_by(0.1) == pytest.approx(1.9, abs=0.05)


def invented(count: int, weights: Any, seed: int = 1) -> tuple[Any, Any, Any]:
    source = np.random.default_rng(seed)
    strength = source.normal(scale=0.55, size=count)
    scores = np.stack([0.25 + strength, np.full(count, -0.12), -strength], axis=1)
    given = np.exp(scores) / np.exp(scores).sum(axis=1, keepdims=True)
    values = np.stack([0.23 * source.normal(size=count), source.choice([-1.0, 0, 0, 0, 1.0], count)], axis=1)
    truth = corrected(given, values @ np.array(weights))
    return given, values, (source.random((count, 1)) > np.cumsum(truth, axis=1)).sum(axis=1)


@pytest.mark.parametrize("spread", [None, 0.02, PENALTY_SPREAD])
def test_the_weights_against_another_optimiser(spread: float | None) -> None:
    given, values, happened = invented(3000, (0.8, -0.3))
    found = fit_weights(given, values, happened, spread)
    sizes = np.sqrt((values**2).mean(axis=0))

    def price(weights: Any) -> float:
        lost = log_losses(corrected(given, values @ weights), happened).sum()
        return float(lost + (0 if spread is None else ((weights * sizes / spread) ** 2).sum() / 2))

    other = minimize(price, np.zeros(2), method="Nelder-Mead", options={"xatol": 1e-9, "fatol": 1e-10})
    assert found.values == pytest.approx(other.x, abs=1e-5)
    assert (found.errors > 0).all()


def test_the_truth_is_found_and_the_penalty_holds_back() -> None:
    truth = np.array([0.8, -0.3])
    given, values, happened = invented(200_000, truth)
    free = fit_weights(given, values, happened, None)
    assert np.abs(free.values - truth).max() < 4 * free.errors.max()
    few = invented(1900, truth)
    held, loose = (fit_weights(*few[:2], few[2], spread) for spread in (PENALTY_SPREAD, None))
    assert np.abs(held.values * held.spreads).sum() < np.abs(loose.values * loose.spreads).sum()
    tight = fit_weights(*few[:2], few[2], 1e-6)
    assert np.abs(tight.values).max() < 1e-6


def test_what_never_happened_gets_no_weight_and_what_is_not_known_does_not_count() -> None:
    given, values, happened = invented(2000, (0.8, -0.3))
    values[:, 1] = 0
    found = fit_weights(given, values, happened, PENALTY_SPREAD)
    assert found.values[1] == 0
    assert found.errors[1] == 0
    alone = fit_weights(given, values[:, :1], happened, PENALTY_SPREAD)
    assert found.values[0] == alone.values[0]
    # A match whose value is 0 has no part in the weight, whatever happened in it.
    values[1500:, 0] = 0
    other = happened.copy()
    other[1500:] = 2 - other[1500:]
    assert fit_weights(given, values, happened, None).values[0] == pytest.approx(
        fit_weights(given, values, other, None).values[0], abs=1e-9
    )
    nothing = fit_weights(given[:0], values[:0], happened[:0], PENALTY_SPREAD)
    assert (nothing.values == 0).all()


# ---- the model ----


class Still:
    """A base that always says the same."""

    fitted: dict[str, Any] = {}  # noqa: RUF012 - only read

    def start_season(self, season: object) -> None: ...

    def learn(self, result: object) -> None: ...

    def forecast(self, match: object) -> Forecast:
        return Forecast(0.45, 0.27, 0.28, notes=("of the base",))


def forecaster(weights: Mapping[str, float], **seen: Sides) -> ContextForecaster:
    observer: Any = SimpleNamespace(
        observe=lambda _: {name.replace("_", "-"): sides for name, sides in seen.items()}, few_results=lambda _: False
    )
    return ContextForecaster(Still(), observer, weights)


def test_a_forecast_by_hand() -> None:
    match: Any = None
    found = forecaster({"form": 0.5, "cup-before": -0.2}, form=(0.1, -0.1), cup_before=(1.0, 0.0)).forecast(match)
    shift = 0.5 * 0.2 - 0.2
    assert tuple(found) == pytest.approx(corrected(np.array([[0.45, 0.27, 0.28]]), np.array([shift]))[0])
    assert found.notes == ("of the base",)
    assert found.circumstances == {"form": (0.1, -0.1), "cup-before": (1.0, 0.0)}


def test_without_a_circumstance_the_base_stays_to_the_last_digit() -> None:
    match: Any = None
    unknown = forecaster({"form": 0.5, "cup-before": -0.2}, form=(0.2, 0.2), cup_before=(None, 1.0)).forecast(match)
    assert tuple(unknown) == (0.45, 0.27, 0.28)
    assert unknown.notes == ("of the base", "cup-before-not-known")
    not_asked = forecaster({"cup-before": -0.2}).forecast(match)
    assert tuple(not_asked) == (0.45, 0.27, 0.28)
    assert not_asked.notes == ("of the base",)
    recorded = forecaster({}, relegation=(1.0, 0.0)).forecast(match)
    assert tuple(recorded) == (0.45, 0.27, 0.28)


@pytest.mark.parametrize(
    "settings", [{"uses": ["weather"]}, {"uses": ["form", "form"]}, {"uses": ["form"], "records": ["form"]},
                 {"base": "original"}, {"base": "context"}],
)  # fmt: skip
def test_wrong_settings_are_refused(settings: Any) -> None:
    with pytest.raises(ValueError, match=r"There is no|named twice"):
        Context(**settings)


# ---- a complete run on invented seasons ----


def seasons() -> tuple[Dataset, dict[int, Outcome], dict[int, tuple[int, int]]]:
    """Three seasons of eight teams and their Champions League."""
    source = random.Random(8)  # noqa: S311 - fictional
    calendar = Calendar(rules=League(matches=14, points_win=3, points_draw=1, in_danger=2))
    teams, calendar.teams = tuple(range(1, 9)), {}
    for year in (2020, 2021, 2022):
        calendar.teams |= {(LEAGUE, year): teams, (CUP, year): (1, 2, 3, 21, 22, 23)}
        pairs = list(permutations(teams, 2))
        source.shuffle(pairs)
        for number, (home, away) in enumerate(pairs):
            when = date(year, 9, 1) + timedelta(days=4 * number)
            strong = (9 - home) / 3
            calendar.play(home, away, when, (int(source.random() * strong * 2), source.randrange(3)), year=year)
            if number % 5 == 0:
                calendar.play(1 + number % 3, 21 + number % 3, when - timedelta(days=3), (source.randrange(3), 1),
                              where=CUP, stage="group-stage", year=year)  # fmt: skip
    dataset = calendar.dataset()
    scores = {one.id: (one.results[0]["full_time_home"], one.results[0]["full_time_away"]) for one in dataset.fixtures}
    ended = {number: OUTCOMES[1 - (home > away) + (home < away)] for number, (home, away) in scores.items()}
    return dataset, ended, scores


@pytest.fixture(scope="module")
def played() -> tuple[Dataset, dict[int, Outcome], dict[int, tuple[int, int]]]:
    return seasons()


def forecasts(played: Any, model: Any, timing: Timing = STANDARD, fitted: dict[str, Any] | None = None) -> list[Any]:
    dataset, ended, scores = played
    past = {number for one in dataset.fixtures if one.start_year == 2021 for number in [one.id]}
    known = {number: ended[number] for number in past}, {number: scores[number] for number in past}
    return forecast_fold(dataset, model, FOLDS[0], known[0], timing, fitted, known[1])


GOALS = {"strength": True, "low_scores": True}


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """The same base with fewer parts, only to be quicker."""
    monkeypatch.setitem(context_module.BASES, "average", lambda: Average(goals=GOALS))


@pytest.mark.usefixtures("quick")
def test_the_model_on_invented_seasons(played: Any) -> None:
    fitted: dict[str, Any] = {}
    found = forecasts(played, Context(uses=("form", "cup-before")), fitted=fitted)
    plain = forecasts(played, Average(goals=GOALS))
    assert [one.ref for one in found] == [one.ref for one in plain]
    about = fitted["2022-23"]
    assert about["matches"] == 68
    assert set(about["weights"]) == {"form", "cup-before"}
    for one, base in zip(found, plain, strict=True):
        seen = one.forecast.circumstances
        shift = sum(row["weight"] * (apart(seen.get(name)) or 0.0) for name, row in about["weights"].items())
        wanted = corrected(np.array([tuple(base.forecast)]), np.array([shift]))[0]
        assert tuple(one.forecast) == pytest.approx(tuple(wanted), abs=1e-14)
        assert one.forecast.conditioned
    # Only writing something down changes no digit of a forecast.
    watching = forecasts(played, Context(records=tuple(KNOWN)))
    assert [tuple(one.forecast) for one in watching] == [tuple(one.forecast) for one in plain]
    # The same again, and through a file.
    again = forecasts_document(forecasts(played, Context(uses=("form", "cup-before"))))
    assert again == forecasts_document(found)
    assert [read_forecast(line)[2] for line in again.splitlines()] == [
        one.forecast for one in sorted(found, key=lambda one: one.ref)
    ]


@pytest.mark.usefixtures("quick")
@pytest.mark.parametrize("timing", [STANDARD, START_OF_DAY, RESULTS_A_DAY_LATER], ids=lambda one: one.name)
def test_weights_come_from_earlier_seasons_and_forecasts_from_earlier_days(played: Any, timing: Timing) -> None:
    """Every result of the scored season from a day on is turned round: neither a weight nor an earlier forecast moves.
    The outcomes that a fit receives are those of the season before only."""
    dataset, ended, scores = played
    cut = date(2022, 12, 1)

    def turned(one: FixtureVersions) -> FixtureVersions:
        if one.schedules[0]["kickoff_date"] < cut:
            return one
        [row] = one.results
        return replace(one, results=({**row, "full_time_home": row["full_time_away"], "full_time_away": 4},))

    other = replace(dataset, fixtures=tuple(turned(one) for one in dataset.fixtures))
    model, first, second = Context(uses=("form", "cup-before")), dict[str, Any](), dict[str, Any]()
    usual = forecasts(played, model, timing, first)
    changed = forecasts((other, ended, scores), model, timing, second)
    assert first == second
    same = [a.forecast == b.forecast for a, b in zip(usual, changed, strict=True) if a.cutoff.date() <= cut]
    later = [a.forecast == b.forecast for a, b in zip(usual, changed, strict=True) if a.cutoff.date() > cut]
    assert all(same)
    assert len(same) > 20
    assert not all(later)

    seen: list[set[int]] = []

    class Spy(Context):
        def fit(self, training: Training) -> Any:
            seen.append({one.start_year for one in dataset.fixtures if one.id in training.outcomes})
            return super().fit(training)

    forecasts(played, Spy(uses=("form",)), timing)
    assert seen == [{2021}]


# ---- scores that agree with the outcome ----

EXPECTED = [(1.5, 1.2, -0.05), (0.02, 10.0, 0.1), (10.0, 0.02, 0.0), (3.1, 0.4, 0.12), (0.02, 0.02, -0.2)]


@pytest.mark.parametrize(("home", "away", "rho"), EXPECTED)
@pytest.mark.parametrize("wanted", [(0.5, 0.3, 0.2), (0.05, 0.05, 0.9), (1 - 2e-9, 1e-9, 1e-9)])
def test_rescaled_scores(home: float, away: float, rho: float, wanted: tuple[float, float, float]) -> None:
    before, after = table(home, away, rho), conditioned_table(home, away, wanted, rho)
    assert (after >= 0).all()
    assert after.sum() == pytest.approx(1, abs=1e-12)
    size = np.arange(MOST + 1)
    lead = np.subtract.outer(size, size)
    for part, probability in zip((lead > 0, lead == 0, lead < 0), wanted, strict=True):
        assert after[part].sum() == pytest.approx(probability, rel=1e-9)
        # within an outcome every score keeps its share
        some = before[part] > 1e-200
        shares = after[part][some] / before[part][some]
        assert shares == pytest.approx(shares[0], rel=1e-12)
    scores = np.array([(0, 0), (1, 0), (0, 1), (2, 2), (3, 1), (0, 6)])
    means = np.full(len(scores), home), np.full(len(scores), away)
    lost = conditioned_losses(*means, scores, np.tile(wanted, (len(scores), 1)), rho)
    assert np.exp(-lost) == pytest.approx(after[scores[:, 0], scores[:, 1]], rel=1e-9)


def test_own_outcomes_leave_the_scores_as_they_are() -> None:
    for home, away, rho in EXPECTED:
        own = outcomes(np.array([home]), np.array([away]), rho)
        assert conditioned_table(home, away, own[0].tolist(), rho) == pytest.approx(table(home, away, rho), rel=1e-12)
        scores = np.array([(7, 12)])
        assert conditioned_losses(np.array([home]), np.array([away]), scores, own, rho) == pytest.approx(
            score_losses(np.array([home]), np.array([away]), scores, rho)
        )


def test_the_tail_is_left_out_and_not_spread() -> None:
    wanted = (0.5, 0.3, 0.2)
    small, large = conditioned_table(4.0, 3.0, wanted, most=5), conditioned_table(4.0, 3.0, wanted)
    assert small == pytest.approx(large[:6, :6], rel=1e-14)
    assert 0.5 < small.sum() < 0.9


def test_impossible_wishes_are_refused() -> None:
    for wanted in ((0.5, 0.5, 0.0), (0.5, 0.3, 0.3), (1.1, -0.2, 0.1)):
        with pytest.raises(ValueError, match="possible outcomes"):
            conditioned_table(1.5, 1.2, wanted)
    assert outcome_of(np.array([(2, 1), (0, 0), (0, 3)])).tolist() == [0, 1, 2]


# ---- the report ----


def described(count_: int, effect: Callable[[np.random.Generator, Any, Any], Any], seed: int = 4) -> list[Scored]:
    """Invented matches of 20 teams. Teams 0 to 3 play in the Champions League, sometimes just before a match."""
    source = np.random.default_rng(seed)
    home = source.integers(0, 20, count_)
    away = (home + source.integers(1, 20, count_)) % 20
    near = np.stack([(side < 4) & (source.random(count_) < 0.3) for side in (home, away)], axis=1).astype(float)
    form = 0.1 * source.normal(size=(count_, 2))
    given = np.tile([0.44, 0.26, 0.30], (count_, 1))
    truth = corrected(given, effect(source, np.stack([home, away], axis=1), near))
    ended = (source.random((count_, 1)) > np.cumsum(truth, axis=1)).sum(axis=1)
    start = datetime(2022, 8, 5, 15, tzinfo=UTC)
    return [
        Scored(
            f"{i:06}", LEAGUE if i % 2 else "b-league", 2022 + i % 2, start + timedelta(days=int(280 * i / count_)),
            (f"T{home[i]}", f"T{away[i]}"), (0.44, 0.26, 0.30), int(ended[i]),
            circumstances={"form": (float(form[i, 0]), float(form[i, 1])),
                           "cup-before": (float(near[i, 0]), float(near[i, 1])),
                           "new-manager": (None, 0.0), "relegation": (0.0, 0.0)},
        )
        for i in range(count_)
    ]  # fmt: skip


def test_an_effect_of_the_moment_is_told_from_one_of_the_team(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contextreport, "SHUFFLES", 99)
    moment = described(12_000, lambda _, teams, near: -0.5 * (near[:, 0] - near[:, 1]))
    always = described(12_000, lambda _, teams, near: -0.5 * ((teams[:, 0] < 4) * 1.0 - (teams[:, 1] < 4)))
    for matches, of_the_moment in ((moment, True), (always, False)):
        found = contextreport.shuffled(matches, "cup-before", lambda one, side: (one.start_year, side), 1)
        assert found is not None
        assert found["weight"] < -0.3
        if of_the_moment:
            assert abs(found["shuffledMean"]) < 0.2
            assert found["asFar"] <= 0.02
        else:
            assert found["shuffledMean"] == pytest.approx(found["weight"], abs=0.15)
            assert found["asFar"] > 0.02


def test_effects_are_estimated_with_an_interval() -> None:
    matches = described(6000, lambda _, teams, near: -0.5 * (near[:, 0] - near[:, 1]))
    found = contextreport.effects(matches)
    assert "new-manager" not in found  # never known for both teams
    assert "relegation" not in found  # never happened
    one = found["cup-before"]["ways"]["beside form"]
    assert one["interval"][0] < -0.5 < one["interval"][1]
    assert one["weight"] == pytest.approx(-0.5, abs=0.2)
    assert set(one["seasons"]) == {"2022", "2023"}
    assert set(found["cup-before"]["sides"]) == {"home team", "away team"}
    assert "beside strength" in found["form"]["ways"]
    values, _ = contextreport.column(matches, "cup-before")
    estimate = contextreport.estimate(matches, {"x": values})["x"]
    assert abs(estimate.influence.mean()) < 1e-9
    # As the standard error of the fit, if matches are taken as independent.
    independent = float(np.std(estimate.influence)) / math.sqrt(len(matches))
    given, happened = np.array([m.probabilities for m in matches]), np.array([m.outcome for m in matches])
    assert independent == pytest.approx(float(fit_weights(given, values[:, None], happened, None).errors[0]), rel=0.1)
    assert Relations(matches).count == 6000


def test_a_month_with_a_single_match_does_not_stop_the_report() -> None:
    matches = described(3000, lambda _, teams, near: -0.5 * (near[:, 0] - near[:, 1]))
    alone = replace(matches[-1], cutoff=datetime(2024, 6, 1, 19, tzinfo=UTC), outcome=0)
    found = contextreport.effects([*matches[:-1], alone])["cup-before"]["ways"]
    assert "beside home advantage by month" in found
    assert not any("2024-06" in columns for columns in contextreport.controls([*matches[:-1], alone]).values())


def test_coverage_keeps_unknown_apart_from_no() -> None:
    rows = contextreport.coverage(described(500, lambda _, teams, near: np.zeros(len(near))))
    [manager] = [one for one in rows if one["circumstance"] == "new-manager" and one["part"] == "all"]
    assert manager["asked"] == manager["notKnown"] == 500
    assert manager["differ"] == 0
    [cup] = [one for one in rows if one["circumstance"] == "cup-before" and one["part"] == "all"]
    assert cup["notKnown"] == 0
    assert cup["teams"] == 4


# ---- the rules of the experiment ----


def test_what_was_announced() -> None:
    assert FAMILY.comparisons == (("context", "average"), ("context", "elo-seasons"), ("context", "elo"))
    assert len(FAMILY.ordered) == 1
    assert FAMILY.gate is not None
    assert (FAMILY.gate.variant, FAMILY.gate.reference, FAMILY.gate.improvement) == ("context", "average", 0.001)
    assert not FAMILY.exploratory
    assert FACTORS.exploratory
    assert FACTORS.gate is None
    goals = read_family("goals")
    for name in ("elo", "elo-seasons", "average"):  # exactly the models that were evaluated before
        assert FAMILY.variants[name] == goals.variants[name]
    for name in ("elo", "average", "goals-dixon-coles"):
        assert FACTORS.variants[name] == goals.variants[name]
    assert FACTORS.variants["context"] == FAMILY.variants["context"]
    assert goals.variants["goals-dixon-coles"].settings == context_module.COMPLETE_GOALS


def finished(ledger: Ledger, name: str, loss: float, *, code: str = "c0de", official: bool = True, matches: int = 3828,
             timing: str = "standard", confirm: bool = False) -> None:  # fmt: skip
    setup = {"family": "context", "variant": name, "timing": timing, "confirm": confirm, "official": official}
    started = ledger.add(
        "started",
        {**setup, "environment": {"code": code}, "protocol": protocol_fingerprint(), "data": {"dataset": "d"}},
    )
    metrics = {"all": {"matches": matches, "logLoss": loss}}
    ledger.add("finished", {**setup, "run": started["number"], "metrics": metrics})


def place(tmp_path: Path) -> Workspace:
    nothing: Any = None
    return Workspace(nothing, Ledger(tmp_path / "ledger.jsonl"), tmp_path, "d", {"code": "c0de", "committed": True})


@pytest.mark.parametrize(("loss", "passed"), [(0.9770, True), (0.9774, True), (0.97751, False), (0.9790, False)])
def test_the_gate(tmp_path: Path, loss: float, passed: bool) -> None:
    here = place(tmp_path)
    finished(here.ledger, "average", 0.9784)
    finished(here.ledger, "context", loss)
    found = measure_gate(here, FAMILY)
    assert found["passed"] is passed
    assert found["improvement"] == pytest.approx(0.9784 - loss)
    here.ledger.add("gate", {"at": "2026-12-30T00:00:00", "family": "context", **found})
    out = StringIO()
    write_list(here.ledger.entries()[-1:], out)
    assert out.getvalue().rstrip().endswith("passed" if passed else "not passed")
    if not passed:
        for action in (
            lambda: run(here, FAMILY, "context", STANDARD, confirm=True),
            lambda: run(here, FAMILY, "average", STANDARD, confirm=True),
            lambda: compare(here, FAMILY, "context", "average", confirm=True),
        ):
            with pytest.raises(NotToBeConfirmedError, match="did not pass its gate"):
                action()


def test_the_gate_wants_official_runs_of_the_same_code(tmp_path: Path) -> None:
    here = place(tmp_path)
    finished(here.ledger, "average", 0.9784)
    for number, wrong in enumerate(({"code": "older"}, {"official": False}, {"matches": 5765})):
        finished(here.ledger, "context", 0.9 - number, **wrong)  # type: ignore[arg-type]
        with pytest.raises(NotToBeConfirmedError):
            measure_gate(here, FAMILY)
    # Other timings and runs with 2024-25 are not what it asks for.
    finished(here.ledger, "context", 0.9790)
    finished(here.ledger, "context", 0.5, timing="start-of-day")
    finished(here.ledger, "context", 0.5, confirm=True)
    assert not measure_gate(here, FAMILY)["passed"]


def test_an_exploratory_family_never_sees_the_last_season(tmp_path: Path) -> None:
    for action in (
        lambda: run(place(tmp_path), FACTORS, "context", STANDARD, confirm=True),
        lambda: compare(place(tmp_path), FACTORS, "context", "average", confirm=True),
    ):
        with pytest.raises(NotToBeConfirmedError, match="exploratory"):
            action()


@pytest.mark.database
def test_the_whole_experiment_on_fictional_seasons(
    reference: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from research.charts import draw_all

    monkeypatch.setitem(context_module.BASES, "average", lambda: Average(goals=GOALS))
    monkeypatch.setattr(original, "MINIMUM_FOR_CALIBRATION", 10)
    monkeypatch.setattr("research.metrics._MINIMUM_FOR_SLOPE", 10)
    monkeypatch.setattr(contextreport, "SHUFFLES", 9)
    fill(reference)
    factors = replace(
        FACTORS, variants={name: one for name, one in FACTORS.variants.items() if name != "context-on-goals"}
    )
    with reading(reference) as connection:
        code = {"code": "c0de", "commit": "0" * 40, "committed": True}
        expected = read_identity(connection).dataset_id
        here = Workspace(connection, Ledger(tmp_path / "ledger.jsonl"), tmp_path / "output", expected, code)
        for name in factors.variants:
            run(here, factors, name, STANDARD, confirm=False)
        material, found = report(here, factors, confirm=False)
        assert json.dumps(report(here, factors, confirm=False)[1]) == json.dumps(found)
        for name in FAMILY.variants:
            run(here, FAMILY, name, STANDARD, confirm=False)
        assert set(measure_gate(here, FAMILY)) >= {"improvement", "passed"}
        main, other = report(here, FAMILY, confirm=False)
    about = found["context"]
    assert {one["circumstance"] for one in about["coverage"]} == set(KNOWN)
    assert {one["variant"] for one in about["weights"]} >= {"context", "with-relegation", "assumed-cup-after"}
    observed = next(one for one in found["overview"] if one["variant"] == "observed")
    average = next(one for one in found["overview"] if one["variant"] == "average")
    assert observed["logLoss"] == pytest.approx(average["logLoss"], abs=0.2)
    lines = found["goalModels"]["scorelines"]
    assert {"observed", "context", "goals-dixon-coles"} <= set(lines["variants"])
    assert any(one["against"] == "goals-dixon-coles" for one in lines["steps"])
    assert "context" in tables(found)
    for folder, one, numbers in (("factors", material, found), ("main", main, other)):
        (tmp_path / folder).mkdir()
        draw_all(tmp_path / folder, one, numbers, [])
        assert (tmp_path / folder / "gains.svg").exists()


def test_conditions_that_leave_a_match_out_are_the_policy_of_the_project() -> None:
    """So that a change of the policy is noticed here."""
    from app.canonical.eligibility import POLICY, Use

    assert Condition.DISPUTED not in POLICY[Use.PLAYED]  # both teams were on the pitch, whatever the score
    assert Condition.NO_RESULT in POLICY[Use.PLAYED]
    assert Condition.RULING not in POLICY[Use.TABLE]
