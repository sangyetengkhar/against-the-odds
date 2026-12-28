"""Which results may be used to train a model on the outcome after 90 minutes. No model exists yet.

A wrong label is worse than a missing one, so a match is left out, with the reason, when

- another source contradicts the result (an open conflict),
- the result was set or confirmed by a decision, or the match was not played to the end, or
- there is no result.

Every source behind the results must allow training.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import Connection, text

from app.canonical.fixtures import ResultBasis, current_season_fixtures
from app.canonical.sources import Operation, require_permission


class Exclusion(StrEnum):
    DISPUTED = "disputed"
    NOT_DECIDED_BY_PLAY = "not_decided_by_play"
    NO_RESULT = "no_result"


@dataclass
class TrainingResults:
    usable: list[dict[str, Any]] = field(default_factory=list)
    excluded: dict[Exclusion, list[int]] = field(default_factory=lambda: defaultdict(list))  # fixture ids


_SOURCES: Final = text("""
    SELECT DISTINCT d.key FROM fixture_results r
    JOIN data_sources d ON d.id = r.source_id
    JOIN fixtures f ON f.id = r.fixture_id
    JOIN seasons s ON s.id = f.season_id
    JOIN competitions c ON c.id = s.competition_id
    WHERE r.accepted AND c.key = :competition AND s.start_year = :start_year
""")


def training_results(connection: Connection, competition: str, start_year: int) -> TrainingResults:
    """The season's results after 90 minutes that are certain enough to learn from."""
    season = {"competition": competition, "start_year": start_year}
    sources = connection.execute(_SOURCES, season).scalars().all()
    if sources:  # a season without any result has nothing to allow
        require_permission(connection, Operation.TRAIN, sources)
    found = TrainingResults()
    for fixture in current_season_fixtures(connection, competition, start_year):
        reason = _exclusion(fixture)
        if reason is None:
            found.usable.append(fixture)
        else:
            found.excluded[reason].append(fixture["fixture_id"])
    return found


def _exclusion(fixture: dict[str, Any]) -> Exclusion | None:
    if fixture["disputed"]:
        return Exclusion.DISPUTED
    if fixture["result_basis"] in (ResultBasis.RULING, ResultBasis.AWAITING_RULING) or fixture["outcome"] in (
        "awarded",
        "cancelled",
    ):
        return Exclusion.NOT_DECIDED_BY_PLAY
    if fixture["full_time_home"] is None:
        return Exclusion.NO_RESULT
    return None
