"""Reference data written and reviewed by hand: sources and their permissions, the six
competitions, and the format and rules of every imported season.

Each rule has its own evidence: regulations.py names the text it rests on, and `assumptions` says what is
assumed where no text states it. `reference_url` is the season's Wikipedia page, at a fixed revision. It
was read to check the rules and is not the basis of any of them (see the source "wikipedia").
Nothing is copied from any source except facts. A rule that changed between seasons is a different
value here, never a condition in code. app/canonical/load_reference.py writes this to the database.

Not included: which league positions led to European places, because that depends on cup winners.
Points deductions and rulings are dated events: see decisions.py.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Final

from app.canonical.sources import Decision, Operation

SEASONS: Final = range(2020, 2026)  # start years: a warm-up season, then five target seasons


@dataclass(frozen=True)
class Source:
    key: str
    name: str
    homepage_url: str
    licence_name: str
    licence_url: str | None
    attribution: str | None
    share_alike: bool
    delete_on_termination: bool
    origin_note: str | None
    terms_reviewed_on: date
    permissions: dict[Operation, tuple[Decision, str]]  # decision and its basis


def _all_allowed(basis: str) -> dict[Operation, tuple[Decision, str]]:
    return dict.fromkeys(Operation, (Decision.ALLOWED, basis))


_VALIDATION_ONLY = "Project decision: used only to check other sources, so share-alike never reaches published data"
_CHECKS_ONLY = "Project decision of 28 December 2026: Wikipedia only confirms or contradicts, no value comes from it"
_NOT_ADDRESSED = "The provider's terms do not address it; ask the provider"

SOURCES: Final = (
    Source(
        key="project",
        name="Against the Odds reference data",
        homepage_url="https://github.com/sangyetengkhar/against-the-odds",
        licence_name="Project data",
        licence_url=None,
        attribution=None,
        share_alike=False,
        delete_on_termination=False,
        origin_note="Facts entered by hand; each row names the page it was checked against",
        terms_reviewed_on=date(2026, 12, 26),
        permissions=_all_allowed("Written by the project"),
    ),
    Source(
        key="openfootball",
        name="openfootball",
        homepage_url="https://github.com/openfootball",
        licence_name="CC0-1.0",
        licence_url="https://creativecommons.org/publicdomain/zero/1.0/",
        attribution=None,
        share_alike=False,
        delete_on_termination=False,
        origin_note="Volunteer data. Its deutschland repository also keeps files copied from OpenLigaDB (not "
        "imported), so agreement between the two is not independent confirmation",
        terms_reviewed_on=date(2026, 12, 26),
        permissions=_all_allowed("CC0 public domain dedication"),
    ),
    Source(
        key="wikidata",
        name="Wikidata",
        homepage_url="https://www.wikidata.org",
        licence_name="CC0-1.0",
        licence_url="https://creativecommons.org/publicdomain/zero/1.0/",
        attribution=None,
        share_alike=False,
        delete_on_termination=False,
        origin_note=None,
        terms_reviewed_on=date(2026, 12, 26),
        permissions=_all_allowed("CC0 public domain dedication"),
    ),
    Source(
        key="openligadb",
        name="OpenLigaDB",
        homepage_url="https://www.openligadb.de",
        licence_name="ODbL-1.0",
        licence_url="https://opendatacommons.org/licenses/odbl/1-0/",
        attribution="Daten von OpenLigaDB (www.openligadb.de), lizenziert unter ODbL 1.0",
        share_alike=True,
        delete_on_termination=False,
        origin_note="Community data; openfootball copied some of it (see openfootball)",
        terms_reviewed_on=date(2026, 12, 26),
        permissions={
            Operation.COLLECT: (Decision.ALLOWED, "ODbL 1.0 and the service's fair-use terms"),
            Operation.STORE: (Decision.ALLOWED, "ODbL 1.0; kept in its own rows, never merged into canonical values"),
            Operation.DISPLAY: (Decision.DENIED, _VALIDATION_ONLY),
            Operation.DERIVE: (Decision.DENIED, _VALIDATION_ONLY),
            Operation.TRAIN: (Decision.DENIED, _VALIDATION_ONLY),
        },
    ),
    # Read by hand to check the other sources. What is stored is the page and whether it agrees.
    Source(
        key="wikipedia",
        name="Wikipedia (English)",
        homepage_url="https://en.wikipedia.org",
        licence_name="CC BY-SA 4.0",
        licence_url="https://creativecommons.org/licenses/by-sa/4.0/",
        attribution=None,
        share_alike=True,
        delete_on_termination=False,
        origin_note="Not independent of Wikidata: each takes facts from the other",
        terms_reviewed_on=date(2026, 12, 28),
        permissions={
            Operation.COLLECT: (Decision.ALLOWED, "Pages are read to check other sources; nothing is imported"),
            Operation.STORE: (Decision.DENIED, _CHECKS_ONLY),
            Operation.DISPLAY: (Decision.DENIED, _CHECKS_ONLY),
            Operation.DERIVE: (Decision.DENIED, _CHECKS_ONLY),
            Operation.TRAIN: (Decision.DENIED, _CHECKS_ONLY),
        },
    ),
    # Contradicts two results of openfootball. Its terms end what may be done with them: see decisions.REPORTS.
    Source(
        key="uefa",
        name="UEFA.com",
        homepage_url="https://www.uefa.com",
        licence_name="UEFA.com terms of 18 March 2025",
        licence_url="https://www.uefa.com/termsconditions/",
        attribution=None,
        share_alike=False,
        delete_on_termination=False,
        origin_note="Two results entered by hand as evidence of a conflict. Nothing is imported",
        terms_reviewed_on=date(2026, 12, 27),
        permissions={
            Operation.COLLECT: (Decision.DENIED, "The terms forbid automated and systematic collection"),
            Operation.STORE: (
                Decision.ALLOWED,
                "Project decision of 27 December 2026, for the two hand-entered results only",
            ),
            Operation.DISPLAY: (Decision.UNKNOWN, "No licence for reuse; the reference may be linked"),
            Operation.DERIVE: (Decision.DENIED, "The terms allow private viewing only"),
            Operation.TRAIN: (Decision.DENIED, "The terms forbid use for developing or training models"),
        },
    ),
    Source(
        key="football-data-org",
        name="football-data.org",
        homepage_url="https://www.football-data.org",
        licence_name="football-data.org terms of 1 June 2018",
        licence_url=None,
        attribution="Football data provided by the Football-Data.org API",
        share_alike=False,
        delete_on_termination=True,
        origin_note=None,
        terms_reviewed_on=date(2026, 12, 24),
        permissions={
            Operation.COLLECT: (Decision.ALLOWED, "The API is offered for this, within the plan's request limits"),
            Operation.STORE: (Decision.UNKNOWN, _NOT_ADDRESSED),
            Operation.DISPLAY: (Decision.UNKNOWN, "Implied by the attribution rule but not stated; ask the provider"),
            Operation.DERIVE: (Decision.UNKNOWN, _NOT_ADDRESSED),
            Operation.TRAIN: (Decision.UNKNOWN, _NOT_ADDRESSED),
        },
    ),
)


@dataclass(frozen=True)
class Competition:
    key: str
    name: str
    kind: str
    country_code: str | None
    time_zone: str  # the zone in which the competition publishes its kick-off times
    external_ids: dict[str, str]  # source key -> identifier there
    # Why openfootball's kick-off times, written without a zone, are read as this time zone.
    openfootball_time_zone_basis: str


_LEAGUE_TIMES = "Assumed: the league's local time. The usual kick-off times of each league fit it"
_CHAMPIONS_LEAGUE_TIMES = "Assumed: Central European time. Matches in London and Istanbul are listed at 21:00"

COMPETITIONS: Final = (
    Competition("premier-league", "Premier League", "domestic_league", "ENG", "Europe/London",
                {"openfootball": "en.1", "football-data-org": "2021"}, _LEAGUE_TIMES),
    Competition("la-liga", "La Liga", "domestic_league", "ESP", "Europe/Madrid",
                {"openfootball": "es.1", "football-data-org": "2014"}, _LEAGUE_TIMES),
    Competition("bundesliga", "Bundesliga", "domestic_league", "GER", "Europe/Berlin",
                {"openfootball": "de.1", "football-data-org": "2002"}, _LEAGUE_TIMES),
    Competition("serie-a", "Serie A", "domestic_league", "ITA", "Europe/Rome",
                {"openfootball": "it.1", "football-data-org": "2019"}, _LEAGUE_TIMES),
    Competition("ligue-1", "Ligue 1", "domestic_league", "FRA", "Europe/Paris",
                {"openfootball": "fr.1", "football-data-org": "2015"}, _LEAGUE_TIMES),
    Competition("champions-league", "UEFA Champions League", "international_cup", None, "Europe/Zurich",
                {"openfootball": "cl", "football-data-org": "2001"}, _CHAMPIONS_LEAGUE_TIMES),
)  # fmt: skip


@dataclass(frozen=True)
class Outcome:
    positions: range
    outcome: str
    next_stage: str | None = None


@dataclass(frozen=True)
class Stage:
    key: str
    name: str
    kind: str
    team_count: int
    reference_url: str  # the page the rules were compared with, not their basis
    group_count: int | None = None
    matches_per_team: int | None = None
    tiebreakers: tuple[str, ...] | None = None
    head_to_head_after_all_meetings: bool | None = None
    legs: int | None = None
    away_goals_rule: bool | None = None
    outcomes: tuple[Outcome, ...] = ()
    assumptions: dict[str, str] = field(default_factory=dict)  # rule -> what is assumed, and why

    @property
    def rules(self) -> tuple[str, ...]:
        """The rules this stage has, each of which needs evidence."""
        if not self.is_table:
            return ("format", "legs", "away_goals", "extra_time_and_penalties", "neutral_venue")
        uses_head_to_head = any(name.startswith("head_to_head") for name in self.tiebreakers or ())
        return (
            "format",
            "points",
            "tiebreakers",
            *(("head_to_head_timing",) if uses_head_to_head else ()),
            "outcomes",
        )

    @property
    def is_table(self) -> bool:
        return self.kind != "knockout"

    @property
    def match_count(self) -> int:
        if self.matches_per_team is not None:
            return self.team_count * self.matches_per_team // 2
        return self.team_count // 2 * (self.legs or 0)


@dataclass(frozen=True)
class Season:
    competition: str
    start_year: int
    starts_on: date
    ends_on: date
    stages: tuple[Stage, ...]


def _page(revision: int) -> str:
    return f"https://en.wikipedia.org/w/index.php?oldid={revision}"


# ---- domestic leagues ----

_GROUP_TIMING_ASSUMED = (
    "The regulations only rank teams once their group is finished; before that, assumed to be by the same criteria"
)
_LEAGUE_TIMING_ASSUMED = (
    "The regulations only define the final table. During the season, assumed that head-to-head waits until the "
    "clubs have met twice"
)
# In order, after points. `only_if_decisive`: what follows applies only when the title, relegation
# or a European place depends on it. `play_off_for_title_or_relegation`: a deciding match for
# those places, before the criteria that follow it. `only_after_all_meetings` and `only_when_complete`:
# what follows waits until the tied teams have met as often as they will, or the stage is finished.
_PREMIER_LEAGUE = (
    "goal_difference", "goals_for", "only_if_decisive", "head_to_head_points", "head_to_head_away_goals_for",
    "play_off",
)  # fmt: skip
_LA_LIGA = (
    "head_to_head_points", "head_to_head_goal_difference", "goal_difference", "goals_for", "disciplinary",
    "play_off",
)  # fmt: skip
# "Head-to-head results" in the Bundesliga is the aggregate score of the two meetings.
_BUNDESLIGA = (
    "goal_difference", "goals_for", "only_after_all_meetings", "head_to_head_goal_difference",
    "head_to_head_away_goals_for", "away_goals_for", "play_off",
)  # fmt: skip
_SERIE_A = (
    "head_to_head_points", "head_to_head_goal_difference", "goal_difference", "goals_for", "drawing_of_lots",
)  # fmt: skip
_SERIE_A_FROM_2022 = ("play_off_for_title_or_relegation", *_SERIE_A)
_LIGUE_1 = (
    "goal_difference", "head_to_head_points", "head_to_head_goal_difference", "head_to_head_goals_for",
    "head_to_head_away_goals_for", "goals_for", "away_goals_for", "disciplinary",
)  # fmt: skip
_LIGUE_1_FROM_2025 = (
    "goal_difference", "head_to_head_points", "head_to_head_goal_difference", "goals_for", "wins", "away_wins",
    "disciplinary", "drawing_of_lots",
)  # fmt: skip


def _relegation(first: int, last: int, play_off: int | None = None) -> tuple[Outcome, ...]:
    direct = Outcome(range(first, last + 1), "relegated")
    return (direct,) if play_off is None else (Outcome(range(play_off, play_off + 1), "relegation_play_off"), direct)


def _league(
    competition: str,
    start_year: int,
    dates: tuple[date, date],
    teams: int,
    tiebreakers: tuple[str, ...],
    relegation: tuple[Outcome, ...],
    revision: int,
) -> Season:
    stage = Stage(
        key="regular-season",
        name="Regular season",
        kind="league",
        team_count=teams,
        reference_url=_page(revision),
        matches_per_team=2 * (teams - 1),
        tiebreakers=tiebreakers,
        head_to_head_after_all_meetings=True,
        outcomes=relegation,
        assumptions={"head_to_head_timing": _LEAGUE_TIMING_ASSUMED} if competition in ("la-liga", "serie-a") else {},
    )
    return Season(competition, start_year, *dates, (stage,))


_THREE_DOWN_OF_20 = _relegation(18, 20)
_BUNDESLIGA_DOWN = _relegation(17, 18, play_off=16)

_LEAGUES = (
    _league("premier-league", 2020, (date(2020, 9, 12), date(2021, 5, 23)), 20, _PREMIER_LEAGUE, _THREE_DOWN_OF_20,
            1392934748),
    _league("premier-league", 2021, (date(2021, 8, 13), date(2022, 5, 22)), 20, _PREMIER_LEAGUE, _THREE_DOWN_OF_20,
            1392934897),
    _league("premier-league", 2022, (date(2022, 8, 5), date(2023, 5, 28)), 20, _PREMIER_LEAGUE, _THREE_DOWN_OF_20,
            1392935491),
    _league("premier-league", 2023, (date(2023, 8, 11), date(2024, 5, 19)), 20, _PREMIER_LEAGUE, _THREE_DOWN_OF_20,
            1392935733),
    _league("premier-league", 2024, (date(2024, 8, 16), date(2025, 5, 25)), 20, _PREMIER_LEAGUE, _THREE_DOWN_OF_20,
            1392936013),
    _league("premier-league", 2025, (date(2025, 8, 15), date(2026, 5, 24)), 20, _PREMIER_LEAGUE, _THREE_DOWN_OF_20,
            1392936205),
    _league("la-liga", 2020, (date(2020, 9, 12), date(2021, 5, 23)), 20, _LA_LIGA, _THREE_DOWN_OF_20, 1393189483),
    _league("la-liga", 2021, (date(2021, 8, 13), date(2022, 5, 22)), 20, _LA_LIGA, _THREE_DOWN_OF_20, 1338146480),
    _league("la-liga", 2022, (date(2022, 8, 12), date(2023, 6, 4)), 20, _LA_LIGA, _THREE_DOWN_OF_20, 1374450024),
    _league("la-liga", 2023, (date(2023, 8, 11), date(2024, 5, 26)), 20, _LA_LIGA, _THREE_DOWN_OF_20, 1374448969),
    _league("la-liga", 2024, (date(2024, 8, 15), date(2025, 5, 25)), 20, _LA_LIGA, _THREE_DOWN_OF_20, 1374449807),
    _league("la-liga", 2025, (date(2025, 8, 15), date(2026, 5, 24)), 20, _LA_LIGA, _THREE_DOWN_OF_20, 1383984003),
    _league("bundesliga", 2020, (date(2020, 9, 18), date(2021, 5, 22)), 18, _BUNDESLIGA, _BUNDESLIGA_DOWN, 1206648331),
    _league("bundesliga", 2021, (date(2021, 8, 13), date(2022, 5, 14)), 18, _BUNDESLIGA, _BUNDESLIGA_DOWN, 1268562825),
    _league("bundesliga", 2022, (date(2022, 8, 5), date(2023, 5, 27)), 18, _BUNDESLIGA, _BUNDESLIGA_DOWN, 1268563662),
    _league("bundesliga", 2023, (date(2023, 8, 18), date(2024, 5, 18)), 18, _BUNDESLIGA, _BUNDESLIGA_DOWN, 1251954388),
    _league("bundesliga", 2024, (date(2024, 8, 23), date(2025, 5, 17)), 18, _BUNDESLIGA, _BUNDESLIGA_DOWN, 1367274159),
    _league("bundesliga", 2025, (date(2025, 8, 22), date(2026, 5, 16)), 18, _BUNDESLIGA, _BUNDESLIGA_DOWN, 1356116444),
    _league("serie-a", 2020, (date(2020, 9, 19), date(2021, 5, 23)), 20, _SERIE_A, _THREE_DOWN_OF_20, 1386554163),
    _league("serie-a", 2021, (date(2021, 8, 21), date(2022, 5, 22)), 20, _SERIE_A, _THREE_DOWN_OF_20, 1286346285),
    _league("serie-a", 2022, (date(2022, 8, 13), date(2023, 6, 4)), 20, _SERIE_A_FROM_2022, _THREE_DOWN_OF_20,
            1385085691),
    _league("serie-a", 2023, (date(2023, 8, 19), date(2024, 6, 2)), 20, _SERIE_A_FROM_2022, _THREE_DOWN_OF_20,
            1360229651),
    _league("serie-a", 2024, (date(2024, 8, 17), date(2025, 5, 25)), 20, _SERIE_A_FROM_2022, _THREE_DOWN_OF_20,
            1385843231),
    _league("serie-a", 2025, (date(2025, 8, 23), date(2026, 5, 24)), 20, _SERIE_A_FROM_2022, _THREE_DOWN_OF_20,
            1381888013),
    # Ligue 1 went from 20 teams to 18: four clubs went down in 2022-23 and nobody played off.
    _league("ligue-1", 2020, (date(2020, 8, 21), date(2021, 5, 23)), 20, _LIGUE_1, _relegation(19, 20, 18),
            1376629183),
    _league("ligue-1", 2021, (date(2021, 8, 6), date(2022, 5, 21)), 20, _LIGUE_1, _relegation(19, 20, 18),
            1376629147),
    _league("ligue-1", 2022, (date(2022, 8, 5), date(2023, 6, 3)), 20, _LIGUE_1, _relegation(17, 20),
            1376625844),
    _league("ligue-1", 2023, (date(2023, 8, 11), date(2024, 5, 19)), 18, _LIGUE_1, _relegation(17, 18, 16),
            1376624874),
    _league("ligue-1", 2024, (date(2024, 8, 16), date(2025, 5, 17)), 18, _LIGUE_1, _relegation(17, 18, 16),
            1355617785),
    _league("ligue-1", 2025, (date(2025, 8, 15), date(2026, 5, 17)), 18, _LIGUE_1_FROM_2025, _relegation(17, 18, 16),
            1356791541),
)  # fmt: skip

# ---- UEFA Champions League (without the qualifying rounds, which are not imported) ----

_GROUP_REST = ("goal_difference", "goals_for", "away_goals_for", "wins", "away_wins", "disciplinary",
               "club_coefficient")  # fmt: skip
_GROUPS = ("head_to_head_points", "head_to_head_goal_difference", "head_to_head_goals_for",
           "head_to_head_among_still_tied", *_GROUP_REST)  # fmt: skip
# The last season of the away goals rule, in groups (between the tied teams) as in ties.
_GROUPS_2020 = ("head_to_head_points", "head_to_head_goal_difference", "head_to_head_goals_for",
                "head_to_head_away_goals_for", "head_to_head_among_still_tied", *_GROUP_REST)  # fmt: skip
_LEAGUE_PHASE = ("goal_difference", "goals_for", "away_goals_for", "wins", "away_wins", "only_when_complete",
                 "opponents_points", "opponents_goal_difference", "opponents_goals_for", "disciplinary",
                 "club_coefficient")  # fmt: skip


def _knockout(reference_url: str, *, away_goals: bool) -> tuple[Stage, ...]:
    rounds = (
        ("round-of-16", "Round of 16", 16),
        ("quarter-finals", "Quarter-finals", 8),
        ("semi-finals", "Semi-finals", 4),
        ("final", "Final", 2),
    )
    return tuple(
        Stage(
            key=key,
            name=name,
            kind="knockout",
            team_count=count,
            reference_url=reference_url,
            legs=1 if count == 2 else 2,
            away_goals_rule=away_goals and count > 2,
        )
        for key, name, count in rounds
    )


def _group_era(start_year: int, dates: tuple[date, date], season_page: int, groups_page: int) -> Season:
    away_goals = start_year == 2020
    groups = Stage(
        key="group-stage",
        name="Group stage",
        kind="groups",
        team_count=32,
        reference_url=_page(groups_page),
        group_count=8,
        matches_per_team=6,
        tiebreakers=_GROUPS_2020 if away_goals else _GROUPS,
        head_to_head_after_all_meetings=False,
        outcomes=(
            Outcome(range(1, 3), "advances", "round-of-16"),
            Outcome(range(3, 4), "other_competition"),  # the Europa League
        ),
        assumptions={"head_to_head_timing": _GROUP_TIMING_ASSUMED},
    )
    knockout = _knockout(_page(season_page), away_goals=away_goals)
    return Season("champions-league", start_year, *dates, (groups, *knockout))


def _league_phase_era(start_year: int, dates: tuple[date, date], season_page: int, phase_page: int) -> Season:
    phase = Stage(
        key="league-phase",
        name="League phase",
        kind="league",
        team_count=36,
        reference_url=_page(phase_page),
        matches_per_team=8,
        tiebreakers=_LEAGUE_PHASE,
        head_to_head_after_all_meetings=False,  # no head-to-head criterion
        outcomes=(
            Outcome(range(1, 9), "advances", "round-of-16"),
            Outcome(range(9, 25), "advances", "knockout-play-offs"),
        ),
    )
    play_offs = Stage(
        key="knockout-play-offs",
        name="Knockout phase play-offs",
        kind="knockout",
        team_count=16,
        reference_url=_page(season_page),
        legs=2,
        away_goals_rule=False,
    )
    knockout = _knockout(_page(season_page), away_goals=False)
    return Season("champions-league", start_year, *dates, (phase, play_offs, *knockout))


_CHAMPIONS_LEAGUE = (
    _group_era(2020, (date(2020, 10, 20), date(2021, 5, 29)), 1388621603, 1371414121),
    _group_era(2021, (date(2021, 9, 14), date(2022, 5, 28)), 1388622894, 1376279952),
    _group_era(2022, (date(2022, 9, 6), date(2023, 6, 10)), 1388623249, 1303952051),
    _group_era(2023, (date(2023, 9, 19), date(2024, 6, 1)), 1388668516, 1371428685),
    _league_phase_era(2024, (date(2024, 9, 17), date(2025, 5, 31)), 1388668068, 1390241909),
    _league_phase_era(2025, (date(2025, 9, 16), date(2026, 5, 30)), 1391711055, 1390420923),
)

ALL_SEASONS: Final = _LEAGUES + _CHAMPIONS_LEAGUE
