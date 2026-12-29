"""Where a match was played, as far as was known at a moment, and what the ground was like.

A club's present ground is never assumed to have been its ground before. A match gets a ground from,
in this order:

1. a statement about the match itself (the finals);
2. for a match known to have been moved: nothing, unless 1. applies;
3. a dated statement of the home team that covers the day;
4. the ground that a second publication confirmed for that team and season.

Anything else stays unknown, and so does a season for which that publication names another ground.
Every ground is Wikidata's. The publication, Wikipedia, only confirms it or shows that it is wrong. So an answer
also says what Wikidata itself supports: whether it dates the team's stay (`dated`), and where it says the
statement comes from (`evidence`). eligibility.py decides from both what a ground may be used for.
Coordinates belong to the ground and do not depend on the day.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import Connection, RowMapping, text

from app.canonical.availability import AVAILABLE_FACT, QueryMode, as_of_parameters
from app.canonical.fixtures import current_season_fixtures
from app.canonical.managers import kickoff_moment
from app.canonical.spells import TEAM_VENUES, Spell, read_history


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
    # Wikidata's own dates put the match or the team there. False: only the season's check does.
    dated: bool = False
    # referenced, wikipedia (the only origin Wikidata names) or none. None: not recorded, or not public yet.
    evidence: str | None = None

    @property
    def sources(self) -> tuple[str, ...]:
        """Where the ground comes from, for require_permission. What confirmed it is `basis`."""
        return () if self.venue_id is None else ("wikidata",)


_FIXTURE_VENUES: Final = """
    SELECT fact.fixture_id, fact.venue_id, fact.neutral, fact.evidence, fact.availability, fact.available_at
    FROM fixture_venues fact WHERE fact.fixture_id = ANY(:fixtures) AND fact.available_at IS NOT NULL
"""
_CHECKS: Final = text("""
    SELECT h.team_id, h.result, h.venue_id, h.availability, h.available_at
    FROM home_ground_checks h JOIN seasons s ON s.id = h.season_id JOIN competitions c ON c.id = s.competition_id
    WHERE c.key = :competition AND s.start_year = :start_year AND h.available_at IS NOT NULL
""")
_LINKS: Final = text("""
    SELECT t.team_id, t.venue_id, fact.evidence
    FROM team_venues t JOIN team_venue_versions fact ON fact.team_venue_id = t.id
    WHERE t.team_id = ANY(:teams) AND fact.accepted AND fact.start_earliest IS NULL ORDER BY fact.id
""")
_MOVED: Final = text("""
    SELECT fixture_id FROM data_issues
    WHERE kind = 'venue_unknown' AND resolved_at IS NULL AND fixture_id = ANY(:fixtures)
""")


class _Grounds:
    """What is stored about some matches and teams of one season, read once and asked about any moment."""

    def __init__(
        self, connection: Connection, competition: str, start_year: int, fixtures: Sequence[int], teams: Sequence[int]
    ) -> None:
        ids = {"fixtures": list(fixtures)}
        season = {"competition": competition, "start_year": start_year}
        self._history = read_history(connection, TEAM_VENUES, teams)
        self._stated = {row["fixture_id"]: row for row in connection.execute(text(_FIXTURE_VENUES), ids).mappings()}
        self._checks = {row["team_id"]: row for row in connection.execute(_CHECKS, season).mappings()}
        # Where the undated links come from. They have no time, so this only describes the ones a check confirmed.
        links = connection.execute(_LINKS, {"teams": list(teams)})
        self._origin = {(row.team_id, row.venue_id): row.evidence for row in links}
        self._moved = set(connection.execute(_MOVED, ids).scalars())

    def of_match(self, fixture_id: int, home_team_id: int, moment: datetime, mode: QueryMode) -> VenueAnswer:
        own = self._stated.get(fixture_id)
        if own is not None and _known(own, moment, mode):
            return VenueAnswer(VenueBasis.MATCH, own["venue_id"], own["neutral"], True, own["evidence"])
        if fixture_id in self._moved:
            return VenueAnswer(VenueBasis.MOVED)
        return self.of_team(home_team_id, moment, mode)

    def of_team(self, team_id: int, moment: datetime, mode: QueryMode) -> VenueAnswer:
        check = self._checks.get(team_id)
        if check is not None and check["result"] == "contradicted":  # a fault of our data, whenever it was found
            return VenueAnswer(VenueBasis.UNKNOWN)
        confirmed = check["venue_id"] if check is not None and _known(check, moment, mode) else None
        day = moment.astimezone(UTC).date()
        known = self._history.as_of(team_id, moment, mode)
        dated = {spell.subject_id: spell for spell in known if spell.covers(day)}
        if len(dated) == 1 and (confirmed is None or confirmed in dated):
            venue_id, spell = dated.popitem()
            return VenueAnswer(VenueBasis.DATED, venue_id, dated=True, evidence=spell.evidence)
        if confirmed is None:
            return VenueAnswer(VenueBasis.UNKNOWN)
        begun = [spell for spell in known if spell.subject_id == confirmed and _begun(spell, day)]
        evidence = begun[-1].evidence if begun else self._origin.get((team_id, confirmed))
        return VenueAnswer(VenueBasis.SEASON_CHECK, confirmed, dated=bool(begun), evidence=evidence)


def _begun(spell: Spell, day: date) -> bool:
    """The stay had certainly begun and the source knows of no end. Whether it went on is for the check to say."""
    return spell.start.latest <= day and spell.end is None and spell.end_state == "not_stated"


def _known(row: RowMapping, moment: datetime, mode: QueryMode) -> bool:
    parameters = as_of_parameters(moment, mode)
    return row["availability"] in parameters["accepted"] and bool(row["available_at"] <= moment)


def season_venues(connection: Connection, competition: str, start_year: int, mode: QueryMode) -> dict[int, VenueAnswer]:
    """The ground of every match (fixture id -> answer), as known at its kick-off."""
    fixtures = [f for f in current_season_fixtures(connection, competition, start_year) if f["kickoff_date"]]
    ids = [fixture["fixture_id"] for fixture in fixtures]
    teams = sorted({fixture["home_team_id"] for fixture in fixtures})
    grounds = _Grounds(connection, competition, start_year, ids, teams)
    return {
        fixture["fixture_id"]: grounds.of_match(
            fixture["fixture_id"],
            fixture["home_team_id"],
            kickoff_moment(fixture["kickoff_at"], fixture["kickoff_date"]),
            mode,
        )
        for fixture in fixtures
    }


def fixture_ground(
    connection: Connection, fixture: Mapping[str, Any], moment: datetime, mode: QueryMode
) -> VenueAnswer:
    """The ground of one match (see fixtures.fixture_today), as known at that moment."""
    match, home = fixture["fixture_id"], fixture["home_team_id"]
    grounds = _Grounds(connection, fixture["competition"], fixture["start_year"], [match], [home])
    return grounds.of_match(match, home, moment, mode)


def home_ground(
    connection: Connection, team_id: int, competition: str, start_year: int, moment: datetime, mode: QueryMode
) -> VenueAnswer:
    """The ground where the team played at home in that season, as known at that moment."""
    return _Grounds(connection, competition, start_year, [], [team_id]).of_team(team_id, moment, mode)


@dataclass(frozen=True)
class Venue:
    id: int
    name: str
    name_is_historical: bool  # False: today's name, because the source has none for that day
    latitude: float | None
    longitude: float | None
    capacity: int | None  # None unless the source dates one that covers the day
    position_evidence: str | None  # the origins that Wikidata names, see VenueAnswer
    capacity_evidence: str | None


_VENUE: Final = f"""
    SELECT v.id, v.name AS current_name, d.latitude, d.longitude, d.position_evidence,
      size.capacity, size.evidence AS capacity_evidence,
      (SELECT fact.name FROM venue_names fact
       WHERE fact.venue_id = v.id AND fact.kind = 'official' AND {AVAILABLE_FACT}
         AND fact.start_latest <= :day AND (fact.end_earliest IS NULL OR fact.end_earliest > :day)
       ORDER BY fact.start_latest DESC, fact.id DESC LIMIT 1) AS name_then
    FROM venues v
    LEFT JOIN LATERAL (
      SELECT * FROM venue_details x WHERE x.venue_id = v.id ORDER BY x.source_revision_id DESC LIMIT 1
    ) d ON TRUE
    LEFT JOIN LATERAL (
      SELECT fact.capacity, fact.evidence FROM venue_capacities fact
      WHERE fact.venue_id = v.id AND {AVAILABLE_FACT}
        AND fact.start_latest <= :day AND (fact.end_earliest IS NULL OR fact.end_earliest > :day)
      ORDER BY fact.start_latest DESC, fact.id DESC LIMIT 1
    ) size ON TRUE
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
        position_evidence=row["position_evidence"],
        capacity_evidence=row["capacity_evidence"],
    )
