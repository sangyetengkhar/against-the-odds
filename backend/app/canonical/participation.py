"""Which teams took part in a season, as far as was known at a chosen time."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import Connection, text

from app.canonical.availability import AVAILABLE_FACT, QueryMode, as_of_parameters

# AVAILABLE_FACT is a module constant, never input.
_TEAMS: Final = text(f"""
    SELECT fact.team_id FROM season_teams fact
    JOIN seasons s ON s.id = fact.season_id
    JOIN competitions c ON c.id = s.competition_id
    WHERE c.key = :competition AND s.start_year = :start_year AND {AVAILABLE_FACT}
""")  # noqa: S608


@dataclass(frozen=True)
class SeasonChange:
    joined: frozenset[int]
    left: frozenset[int]


def season_team_ids(
    connection: Connection, competition: str, start_year: int, *, as_of: datetime, mode: QueryMode
) -> frozenset[int]:
    parameters = {"competition": competition, "start_year": start_year} | as_of_parameters(as_of, mode)
    return frozenset(connection.execute(_TEAMS, parameters).scalars())


def season_change(
    connection: Connection, competition: str, start_year: int, *, as_of: datetime, mode: QueryMode
) -> SeasonChange | None:
    """Teams that joined and left since the season before: in a domestic league, the promoted and
    the relegated. None when either season's teams were not known, rather than calling every
    team promoted."""
    before = season_team_ids(connection, competition, start_year - 1, as_of=as_of, mode=mode)
    after = season_team_ids(connection, competition, start_year, as_of=as_of, mode=mode)
    if not before or not after:
        return None
    return SeasonChange(joined=after - before, left=before - after)
