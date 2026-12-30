"""What recent form alone is worth: the difference in points per match between two teams, and nothing else.

Matches are put into five groups by that difference, and the forecast is how often each outcome happened in the group in
the fitted seasons. The groups were chosen before the first run and are not a setting, so nothing is tuned.
"""

from bisect import bisect
from collections import Counter, deque
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Final

from app.canonical.ties import Outcome
from research.models import Forecast, Forecaster, Training, outcome_frequencies
from research.replay import Match, Result, Season

WINDOW: Final = 5  # the last matches in the data, in any of the six competitions, also from last season
MINIMUM: Final = 3
# Points per match, home minus away. Over five matches each: 7 points or more, 3 to 6, within 2.
LIMITS: Final = (-1.3, -0.5, 0.5, 1.3)
TOO_FEW: Final = "too-few-matches"


@dataclass(frozen=True)
class RecentForm:
    def fit(self, training: Training) -> Forecaster:
        everywhere: Counter[Outcome] = Counter()
        of_group: dict[int, Counter[Outcome]] = {}
        table = _Table()
        for moment in training.replay():
            for result in moment.results:
                table.learn(result)
            for match in moment.matches:
                if (outcome := training.outcomes.get(match.fixture_id)) is None:
                    continue
                everywhere[outcome] += 1
                if (group := table.group(match)) is not None:
                    of_group.setdefault(group, Counter())[outcome] += 1
        groups = {group: outcome_frequencies(counts) for group, counts in of_group.items()}
        return _FormForecaster(outcome_frequencies(everywhere), groups)


@dataclass
class _Table:
    """The points of each team's last matches."""

    points: dict[int, deque[int]] = field(default_factory=dict)

    def learn(self, result: Result) -> None:
        goals = (result.home_goals, result.away_goals)
        for team, own, other in ((result.home_team_id, *goals), (result.away_team_id, *reversed(goals))):
            self.points.setdefault(team, deque(maxlen=WINDOW)).append(3 if own > other else 1 if own == other else 0)

    def group(self, match: Match) -> int | None:
        home, away = (self.points.get(team, ()) for team in (match.home_team_id, match.away_team_id))
        if min(len(home), len(away)) < MINIMUM:
            return None
        return bisect(LIMITS, sum(home) / len(home) - sum(away) / len(away))


class _FormForecaster:
    def __init__(self, everywhere: Forecast, groups: Mapping[int, Forecast]) -> None:
        self._everywhere = everywhere
        self._groups = groups
        self._table = _Table()

    def start_season(self, season: Season) -> None:
        pass

    def learn(self, result: Result) -> None:
        self._table.learn(result)

    def forecast(self, match: Match) -> Forecast:
        group = self._table.group(match)
        if group is None or group not in self._groups:
            return replace(self._everywhere, notes=(TOO_FEW,))
        return self._groups[group]
