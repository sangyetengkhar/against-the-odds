"""Which canonical team and fixture the application's own matches mean.

The `matches` table stays as it is: its ids carry the users' predictions, and its rows are the provider's.
This module only reads it. Nothing it finds is stored, and nothing is copied into the canonical data, because
the provider's permission to store is not settled (see app/canonical/reference.py).

A team is identified by the provider's own id, whose spellings are looked up in this order:

1. existing_teams.json, where a person linked the spelling with one of our teams or noted that there is none;
2. a spelling that a source of the canonical data uses for exactly one team in the same country.

A club keeps its id in every competition, so one that is known from its league is also known in a cup. If
two spellings of one id mean different teams, or two ids mean the same team, nobody is linked: that is for a person
to decide. Names are never compared approximately.

A match is linked with a fixture if its competition and season were imported, both teams are linked and exactly
one fixture has them at home and away. Until then the saved match is the only record of it (`authority`).
"""

import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import Any, Final

from sqlalchemy import Connection, text

from app.canonical.identity import clean_name
from app.config import COMPETITION_IDS

# The provider in `matches` -> its number of a competition (league_id) -> ours. Only the competition the application
# is configured for, with the number it already uses: the canonical data holds none of the provider's numbers. The
# fictional fixtures and the retired api-football rows are not here: they are never linked with real history.
COMPETITIONS_OF_PROVIDER: Final[Mapping[str, Mapping[int, str]]] = {
    "football-data": {COMPETITION_IDS["PL"]: "premier-league"}
}

type Spelling = tuple[str, str]  # country, name


class TeamStatus(StrEnum):
    LINKED = "linked"
    WITHOUT_TEAM = "without_team"  # reviewed: the club is in none of the imported seasons
    NOT_REVIEWED = "not_reviewed"
    AMBIGUOUS = "ambiguous"  # the evidence contradicts itself, such as two teams, or a team where none was expected


class MatchStatus(StrEnum):
    LINKED = "linked"
    PROVIDER_NOT_LINKED = "provider_not_linked"  # fictional matches, or a provider no longer used
    COMPETITION_NOT_LINKED = "competition_not_linked"
    SEASON_NOT_IMPORTED = "season_not_imported"
    TEAM_NOT_LINKED = "team_not_linked"
    NO_FIXTURE = "no_fixture"
    SEVERAL_FIXTURES = "several_fixtures"


class Authority(StrEnum):
    """Which record says what is known about a match."""

    CANONICAL = "canonical"
    SAVED_MATCH = "saved_match"  # the application's own row; nothing in the canonical data


@dataclass(frozen=True)
class TeamIdentity:
    external_id: int  # the provider's, unique within one provider
    names: tuple[str, ...]  # as the provider writes them
    status: TeamStatus
    team_id: int | None = None  # ours, only when linked
    reviewed: bool = False  # False: linked by an exact spelling


@dataclass(frozen=True)
class MatchIdentity:
    match_id: int
    status: MatchStatus
    home: TeamIdentity | None = None  # None only if the provider is not linked
    away: TeamIdentity | None = None
    competition: str | None = None
    start_year: int | None = None
    fixture_id: int | None = None
    same_kickoff: bool | None = None  # None without a fixture, or if its time is not known

    @property
    def authority(self) -> Authority:
        return Authority.CANONICAL if self.status is MatchStatus.LINKED else Authority.SAVED_MATCH


@dataclass(frozen=True)
class ReviewedTeams:
    provider: str
    linked: Mapping[Spelling, str]  # -> the canonical team's name in that country
    without_team: Mapping[Spelling, str]  # -> why


class ReviewError(ValueError):
    """existing_teams.json contradicts itself or the database."""


@cache
def read_reviewed_teams() -> ReviewedTeams:
    path = Path(__file__).with_name("existing_teams.json")
    return parse_reviewed_teams(json.loads(path.read_text(encoding="utf-8")))


def parse_reviewed_teams(document: Mapping[str, Any]) -> ReviewedTeams:
    linked = [((entry["country"], clean_name(entry["spelling"])), entry["team"]) for entry in document["teams"]]
    without = [
        ((entry["country"], clean_name(entry["spelling"])), entry["reason"]) for entry in document["withoutTeam"]
    ]
    spellings = [spelling for spelling, _value in [*linked, *without]]
    if len(set(spellings)) != len(spellings):
        raise ReviewError("A spelling is listed twice")
    if document["provider"] not in COMPETITIONS_OF_PROVIDER:
        raise ReviewError(f"Unknown provider {document['provider']!r}")
    return ReviewedTeams(document["provider"], dict(linked), dict(without))


# ---- teams ----

_SAVED_TEAMS: Final = text("""
    SELECT DISTINCT side.external_id, side.name, c.country_code
    FROM matches m
    CROSS JOIN LATERAL (VALUES (m.home_team_id, m.home_team), (m.away_team_id, m.away_team)) AS side (external_id, name)
    LEFT JOIN competitions c ON c.key = CAST(:competitions AS jsonb) -> m.provider ->> m.league_id::text
    WHERE m.provider = :provider
    ORDER BY side.external_id, side.name
""")
_CANONICAL_NAMES: Final = text("SELECT country_code, name, team_id FROM team_names")
_TEAMS: Final = text("SELECT country_code, name, id FROM teams")


def team_identities(
    connection: Connection, provider: str, *, reviewed: ReviewedTeams | None = None
) -> dict[int, TeamIdentity]:
    """Every team in the provider's saved matches, by the provider's id. Empty for a provider without links."""
    if provider not in COMPETITIONS_OF_PROVIDER:
        return {}
    review = reviewed or read_reviewed_teams()
    if review.provider != provider:
        review = ReviewedTeams(provider, {}, {})
    exact: defaultdict[Spelling, set[int]] = defaultdict(set)
    for country, name, team_id in connection.execute(_CANONICAL_NAMES):
        exact[country, name].add(team_id)
    decided = _reviewed_ids(connection, review)

    spellings: defaultdict[int, set[tuple[str | None, str]]] = defaultdict(set)
    parameters = {"provider": provider, "competitions": json.dumps(COMPETITIONS_OF_PROVIDER)}
    for external_id, name, country in connection.execute(_SAVED_TEAMS, parameters):
        spellings[external_id].add((country, clean_name(name)))
    found = {
        external_id: _identify(external_id, stated, decided, review, exact) for external_id, stated in spellings.items()
    }
    owners: defaultdict[int, list[int]] = defaultdict(list)
    for identity in found.values():
        if identity.team_id is not None:
            owners[identity.team_id].append(identity.external_id)
    for external_ids in owners.values():
        if len(external_ids) > 1:
            for external_id in external_ids:
                found[external_id] = TeamIdentity(external_id, found[external_id].names, TeamStatus.AMBIGUOUS)
    return found


def _reviewed_ids(connection: Connection, review: ReviewedTeams) -> dict[Spelling, int]:
    teams = {(country, name): team_id for country, name, team_id in connection.execute(_TEAMS)}
    if not teams:  # nothing imported yet
        return {}
    missing = sorted(team for (country, _spelling), team in review.linked.items() if (country, team) not in teams)
    if missing:
        raise ReviewError(f"existing_teams.json names teams that are not in the database: {', '.join(missing)}")
    return {spelling: teams[spelling[0], team] for spelling, team in review.linked.items()}


def _identify(
    external_id: int,
    stated: set[tuple[str | None, str]],
    decided: Mapping[Spelling, int],
    review: ReviewedTeams,
    exact: Mapping[Spelling, set[int]],
) -> TeamIdentity:
    names = tuple(sorted({name for _country, name in stated}))
    known = [(country, name) for country, name in stated if country is not None]
    linked = {decided[spelling] for spelling in known if spelling in decided}
    without = [spelling for spelling in known if spelling in review.without_team]
    by_name = {team_id for spelling in known if spelling not in decided for team_id in exact.get(spelling, ())}
    if len(linked | by_name) > 1 or (without and linked | by_name):
        return TeamIdentity(external_id, names, TeamStatus.AMBIGUOUS)
    if without:
        return TeamIdentity(external_id, names, TeamStatus.WITHOUT_TEAM, reviewed=True)
    if linked | by_name:
        return TeamIdentity(external_id, names, TeamStatus.LINKED, next(iter(linked | by_name)), bool(linked))
    return TeamIdentity(external_id, names, TeamStatus.NOT_REVIEWED)


# ---- matches ----

_MATCHES: Final = text("""
    SELECT m.id, m.provider, m.home_team_id, m.away_team_id, m.kickoff_at, m.season AS start_year,
           c.key AS competition, s.id AS season_id
    FROM matches m
    LEFT JOIN competitions c ON c.key = CAST(:competitions AS jsonb) -> m.provider ->> m.league_id::text
    LEFT JOIN seasons s ON s.competition_id = c.id AND s.start_year = m.season
    WHERE CAST(:match_id AS integer) IS NULL OR m.id = :match_id
    ORDER BY m.id
""")
_FIXTURES: Final = text("""
    SELECT f.id, f.season_id, f.home_team_id, f.away_team_id, s.kickoff_at FROM fixtures f
    LEFT JOIN LATERAL (
      SELECT kickoff_at FROM fixture_schedules v WHERE v.fixture_id = f.id AND v.accepted ORDER BY v.id DESC LIMIT 1
    ) s ON TRUE
    WHERE f.season_id = ANY(:seasons)
""")


def match_identities(
    connection: Connection, match_id: int | None = None, *, reviewed: ReviewedTeams | None = None
) -> list[MatchIdentity]:
    """All saved matches, or the one with that id (an empty list if there is none), in the order of their ids."""
    parameters = {"competitions": json.dumps(COMPETITIONS_OF_PROVIDER), "match_id": match_id}
    matches = connection.execute(_MATCHES, parameters).all()
    teams = {
        provider: team_identities(connection, provider, reviewed=reviewed)
        for provider in {match.provider for match in matches}
    }
    seasons = sorted({match.season_id for match in matches if match.season_id is not None})
    fixtures: defaultdict[tuple[int, int, int], list[Any]] = defaultdict(list)
    if seasons:
        for fixture in connection.execute(_FIXTURES, {"seasons": seasons}):
            fixtures[fixture.season_id, fixture.home_team_id, fixture.away_team_id].append(fixture)
    return [_match_identity(match, teams[match.provider], fixtures) for match in matches]


def _match_identity(
    match: Any, teams: Mapping[int, TeamIdentity], fixtures: Mapping[tuple[int, int, int], Sequence[Any]]
) -> MatchIdentity:
    if not teams:
        return MatchIdentity(match.id, MatchStatus.PROVIDER_NOT_LINKED)
    home, away = teams[match.home_team_id], teams[match.away_team_id]

    def identity(status: MatchStatus, **more: Any) -> MatchIdentity:
        return MatchIdentity(match.id, status, home, away, match.competition, match.start_year, **more)

    if match.competition is None:
        return identity(MatchStatus.COMPETITION_NOT_LINKED)
    if match.season_id is None:
        return identity(MatchStatus.SEASON_NOT_IMPORTED)
    if home.team_id is None or away.team_id is None:
        return identity(MatchStatus.TEAM_NOT_LINKED)
    found = fixtures.get((match.season_id, home.team_id, away.team_id), ())
    if len(found) != 1:
        return identity(MatchStatus.SEVERAL_FIXTURES if found else MatchStatus.NO_FIXTURE)
    planned = found[0].kickoff_at
    same = None if planned is None else planned == match.kickoff_at
    return identity(MatchStatus.LINKED, fixture_id=found[0].id, same_kickoff=same)
