"""Where a match was played, as far as was known at a moment, and what the ground was like.

A club's present ground is never assumed to have been its ground before. A match gets a ground from,
in this order:

1. a statement about the match itself (the finals);
2. for a match known to have been moved: nothing, unless 1. applies;
3. a dated statement of the home team that covers the day;
4. the ground that a second publication confirmed for that team and season.

Anything else stays unknown, and so does a season for which that publication names another ground.
The publication is Wikipedia, which may check our data but not feed a forecast or a model. So an answer names
its `sources`: 4. needs both Wikidata and Wikipedia, and require_permission refuses it for those uses.
Coordinates belong to the ground and do not depend on the day.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import Connection, text

from app.canonical.availability import AVAILABLE_FACT, QueryMode, as_of_parameters
from app.canonical.fixtures import current_season_fixtures
from app.canonical.managers import kickoff_moment
from app.canonical.spells import TEAM_VENUES, SpellHistory, read_history


class VenueBasis(StrEnum):
    MATCH = "match"  # stated for the match
    DATED = "dated"  # the home team's ground by the dates of the source
    SEASON_CHECK = "season_check"  # confirmed for the season
    MOVED = "moved"  # not at the home team's ground; which one is not in the data
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class VenueAnswer:
    basis: VenueBasis
    venue_id: int | None = None
    neutral: bool = False

    @property
    def sources(self) -> tuple[str, ...]:
        """Every source the answer depends on, for require_permission."""
        if self.venue_id is None:
            return ()
        return ("wikidata", "wikipedia") if self.basis is VenueBasis.SEASON_CHECK else ("wikidata",)


_FIXTURE_VENUES: Final = """
    SELECT fact.fixture_id, fact.venue_id, fact.neutral, fact.availability, fact.available_at
    FROM fixture_venues fact WHERE fact.fixture_id = ANY(:fixtures) AND fact.available_at IS NOT NULL
"""
_CHECKS: Final = text("""
    SELECT h.team_id, h.result, h.venue_id, h.availability, h.available_at
    FROM home_ground_checks h JOIN seasons s ON s.id = h.season_id JOIN competitions c ON c.id = s.competition_id
    WHERE c.key = :competition AND s.start_year = :start_year AND h.available_at IS NOT NULL
""")
_MOVED: Final = text("""
    SELECT fixture_id FROM data_issues
    WHERE kind = 'venue_unknown' AND resolved_at IS NULL AND fixture_id = ANY(:fixtures)
""")


def season_venues(connection: Connection, competition: str, start_year: int, mode: QueryMode) -> dict[int, VenueAnswer]:
    """The ground of every match (fixture id -> answer), as known at its kick-off."""
    fixtures = [f for f in current_season_fixtures(connection, competition, start_year) if f["kickoff_date"]]
    ids = {"fixtures": [fixture["fixture_id"] for fixture in fixtures]}
    history = read_history(connection, TEAM_VENUES, sorted({fixture["home_team_id"] for fixture in fixtures}))
    stated = {row["fixture_id"]: row for row in connection.execute(text(_FIXTURE_VENUES), ids).mappings()}
    season = {"competition": competition, "start_year": start_year}
    checks = {row["team_id"]: row for row in connection.execute(_CHECKS, season).mappings()}
    moved = set(connection.execute(_MOVED, ids).scalars())
    answers = {}
    for fixture in fixtures:
        moment = kickoff_moment(fixture["kickoff_at"], fixture["kickoff_date"])
        accepted = as_of_parameters(moment, mode)["accepted"]

        def known(row: Any, moment: datetime = moment, accepted: Sequence[str] = accepted) -> bool:
            return row is not None and row["availability"] in accepted and row["available_at"] <= moment

        own, check = stated.get(fixture["fixture_id"]), checks.get(fixture["home_team_id"])
        if known(own) and own is not None:
            answers[fixture["fixture_id"]] = VenueAnswer(VenueBasis.MATCH, own["venue_id"], own["neutral"])
        elif fixture["fixture_id"] in moved:
            answers[fixture["fixture_id"]] = VenueAnswer(VenueBasis.MOVED)
        elif check is not None and check["result"] == "contradicted":  # a fault of our data, whenever it was found
            answers[fixture["fixture_id"]] = VenueAnswer(VenueBasis.UNKNOWN)
        else:
            answers[fixture["fixture_id"]] = _home_ground(
                history, fixture["home_team_id"], moment, mode, check["venue_id"] if check and known(check) else None
            )
    return answers


def _home_ground(
    history: SpellHistory, team_id: int, moment: datetime, mode: QueryMode, confirmed: int | None
) -> VenueAnswer:
    day = moment.astimezone(UTC).date()
    dated = {spell.subject_id for spell in history.as_of(team_id, moment, mode) if spell.covers(day)}
    if len(dated) == 1 and (confirmed is None or confirmed in dated):
        return VenueAnswer(VenueBasis.DATED, dated.pop())
    if confirmed is not None:
        return VenueAnswer(VenueBasis.SEASON_CHECK, confirmed)
    return VenueAnswer(VenueBasis.UNKNOWN)


@dataclass(frozen=True)
class Venue:
    id: int
    name: str
    name_is_historical: bool  # False: today's name, because the source has none for that day
    latitude: float | None
    longitude: float | None
    capacity: int | None  # None unless the source dates one that covers the day


_VENUE: Final = f"""
    SELECT v.id, v.name AS current_name, d.latitude, d.longitude,
      (SELECT fact.name FROM venue_names fact
       WHERE fact.venue_id = v.id AND fact.kind = 'official' AND {AVAILABLE_FACT}
         AND fact.start_latest <= :day AND (fact.end_earliest IS NULL OR fact.end_earliest > :day)
       ORDER BY fact.start_latest DESC, fact.id DESC LIMIT 1) AS name_then,
      (SELECT fact.capacity FROM venue_capacities fact
       WHERE fact.venue_id = v.id AND {AVAILABLE_FACT}
         AND fact.start_latest <= :day AND (fact.end_earliest IS NULL OR fact.end_earliest > :day)
       ORDER BY fact.start_latest DESC, fact.id DESC LIMIT 1) AS capacity
    FROM venues v
    LEFT JOIN LATERAL (
      SELECT * FROM venue_details x WHERE x.venue_id = v.id ORDER BY x.source_revision_id DESC LIMIT 1
    ) d ON TRUE
    WHERE v.id = :venue_id
"""  # noqa: S608 - module constants


def venue_as_of(connection: Connection, venue_id: int, moment: datetime, mode: QueryMode) -> Venue:
    parameters = as_of_parameters(moment, mode) | {"venue_id": venue_id, "day": moment.astimezone(UTC).date()}
    row = connection.execute(text(_VENUE), parameters).mappings().one()
    return Venue(
        id=row["id"],
        name=row["name_then"] or row["current_name"],
        name_is_historical=row["name_then"] is not None,
        latitude=row["latitude"],
        longitude=row["longitude"],
        capacity=row["capacity"],
    )
