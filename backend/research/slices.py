"""The parts of the matches that a report looks at separately, chosen before the first run.

They describe a match, not its outcome, and are never given to a model. Every finding about one of them is exploratory:
there are many, they overlap, and some would look remarkable by chance alone.
"""

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

from research.dataset import Dataset
from research.replay import STANDARD, replay

CUP: Final = "champions-league"
_GROUP_STAGES: Final = frozenset({"group-stage", "league-phase"})


@dataclass(frozen=True)
class Situation:
    """What was special about a match, as known at its cutoff. In pairs: home team, away team."""

    competition: str
    start_year: int
    stage: str
    matchday: int  # 1 for the first match of the season in this competition, of the team that has played fewer
    known: tuple[int, int]  # results known this season in this competition
    promoted: tuple[bool, bool]  # not in this league the season before
    new: tuple[bool, bool]  # in none of the six competitions in an earlier season of the data
    meetings: int  # earlier ones in the data with a usable result

    @property
    def is_league(self) -> bool:
        return self.competition != CUP


def situations(dataset: Dataset) -> dict[str, Situation]:
    """Of every match that can be forecast, by its name."""
    found = {}
    played: Counter[tuple[str, int, int]] = Counter()
    known: Counter[tuple[str, int, int]] = Counter()
    met: Counter[frozenset[int]] = Counter()
    joined: dict[tuple[str, int], frozenset[int]] = {}
    first_year: dict[int, int] = {}
    for row in dataset.season_teams:
        first_year[row["team_id"]] = min(row["start_year"], first_year.get(row["team_id"], row["start_year"]))
    for moment in replay(dataset, STANDARD):
        joined |= {(one.competition, one.start_year): one.joined or frozenset() for one in moment.seasons}
        for result in moment.results:
            season, teams = (result.competition, result.start_year), (result.home_team_id, result.away_team_id)
            known.update((*season, team) for team in teams)
            met[frozenset(teams)] += 1
        for match in moment.matches:
            season, teams = (match.competition, match.start_year), (match.home_team_id, match.away_team_id)
            home, away = teams
            new = joined.get(season, frozenset()) if match.competition != CUP else frozenset()
            found[match.ref] = Situation(
                *season,
                stage=match.stage,
                matchday=1 + min(played[*season, team] for team in teams),
                known=(known[*season, home], known[*season, away]),
                promoted=(home in new, away in new),
                new=(first_year[home] == match.start_year, first_year[away] == match.start_year),
                meetings=met[frozenset(teams)],
            )
        for match in moment.matches:
            played.update((match.competition, match.start_year, t) for t in (match.home_team_id, match.away_team_id))
    return found


SLICES: Final[Mapping[str, Callable[[Situation], bool]]] = {
    "leagues, matchdays 1 to 5": lambda one: one.is_league and one.matchday <= 5,
    "leagues, matchdays 6 to 19": lambda one: one.is_league and 6 <= one.matchday <= 19,
    "leagues, matchday 20 and later": lambda one: one.is_league and one.matchday >= 20,
    "a team without a result this season": lambda one: min(one.known) == 0,
    "1 or 2 results of the team with fewer": lambda one: min(one.known) in (1, 2),
    "3 or 4 results": lambda one: min(one.known) in (3, 4),
    "5 to 9 results": lambda one: 5 <= min(one.known) <= 9,
    "10 results or more": lambda one: min(one.known) >= 10,
    "promoted team at home": lambda one: one.promoted == (True, False),
    "promoted team away": lambda one: one.promoted == (False, True),
    "two promoted teams": lambda one: one.promoted == (True, True),
    "league match without a promoted team": lambda one: one.is_league and not any(one.promoted),
    "a team new to the data": lambda one: any(one.new),
    "Champions League, groups and league phase": lambda one: not one.is_league and one.stage in _GROUP_STAGES,
    "Champions League, knockout rounds": lambda one: not one.is_league and one.stage not in _GROUP_STAGES,
    "no earlier meeting known": lambda one: one.meetings == 0,
    "1 to 3 earlier meetings": lambda one: 1 <= one.meetings <= 3,
    "4 earlier meetings or more": lambda one: one.meetings >= 4,
}
