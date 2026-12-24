"""Database access for the `matches` table: a port of server/src/models/matchModel.js.

Every match belongs to one provider; lookups by season are always scoped to provider, league
and season, so rows of another provider (including the old `api-football` rows) are never
returned or changed by a scope they do not belong to.

The SQL is Express's own (only `$1` placeholders become named parameters), with the same
column aliases, so rows come back with the same camelCase keys in the same order.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Final, TypedDict, cast

from sqlalchemy import text

from app.db.engine import Database

# Maps snake_case columns to the camelCase shape the API returns.
MATCH_COLUMNS: Final = """
  id,
  provider,
  external_match_id AS "externalMatchId",
  league_id         AS "leagueId",
  season,
  competition,
  competition_logo  AS "competitionLogo",
  round,
  venue,
  home_team_id      AS "homeTeamId",
  home_team         AS "homeTeam",
  home_team_logo    AS "homeTeamLogo",
  away_team_id      AS "awayTeamId",
  away_team         AS "awayTeam",
  away_team_logo    AS "awayTeamLogo",
  kickoff_at        AS "kickoffAt",
  status,
  home_score        AS "homeScore",
  away_score        AS "awayScore",
  updated_at        AS "updatedAt"
"""

# Quirk kept from Express: a conflict does not update league_id, season or the team ids.
UPSERT_MATCH = text("""
  INSERT INTO matches (
    provider, external_match_id, league_id, season, competition, competition_logo, round, venue,
    home_team_id, home_team, home_team_logo, away_team_id, away_team, away_team_logo,
    kickoff_at, status, home_score, away_score, updated_at)
  VALUES (
    :provider, :externalMatchId, :leagueId, :season, :competition, :competitionLogo, :round, :venue,
    :homeTeamId, :homeTeam, :homeTeamLogo, :awayTeamId, :awayTeam, :awayTeamLogo,
    :kickoffAt, :status, :homeScore, :awayScore, NOW())
  ON CONFLICT (provider, external_match_id) DO UPDATE SET
    competition = EXCLUDED.competition, competition_logo = EXCLUDED.competition_logo,
    round = EXCLUDED.round, venue = EXCLUDED.venue,
    home_team = EXCLUDED.home_team, home_team_logo = EXCLUDED.home_team_logo,
    away_team = EXCLUDED.away_team, away_team_logo = EXCLUDED.away_team_logo,
    kickoff_at = EXCLUDED.kickoff_at, status = EXCLUDED.status,
    home_score = EXCLUDED.home_score, away_score = EXCLUDED.away_score,
    updated_at = NOW()""")

FIND_MATCHES_BY_SEASON = text(
    f"SELECT {MATCH_COLUMNS} FROM matches "  # noqa: S608 - module constant only
    "WHERE provider = :provider AND league_id = :league_id AND season = :season "
    "ORDER BY kickoff_at ASC, id ASC"
)
FIND_MATCH_BY_ID = text(f"SELECT {MATCH_COLUMNS} FROM matches WHERE id = :id")  # noqa: S608 - module constant only
GET_LAST_SYNCED_AT = text(
    'SELECT MAX(updated_at) AS "lastSyncedAt" FROM matches '
    "WHERE provider = :provider AND league_id = :league_id AND season = :season"
)

# The upsert's parameters: the provider's normalised match fields (camelCase, as in JavaScript).
UPSERT_FIELDS: Final = (
    "provider",
    "externalMatchId",
    "leagueId",
    "season",
    "competition",
    "competitionLogo",
    "round",
    "venue",
    "homeTeamId",
    "homeTeam",
    "homeTeamLogo",
    "awayTeamId",
    "awayTeam",
    "awayTeamLogo",
    "kickoffAt",
    "status",
    "homeScore",
    "awayScore",
)


class Match(TypedDict):
    """A stored match. kickoffAt and updatedAt are timezone-aware datetimes."""

    id: int
    provider: str
    externalMatchId: int
    leagueId: int
    season: int
    competition: str
    competitionLogo: str | None
    round: str | None
    venue: str | None
    homeTeamId: int
    homeTeam: str
    homeTeamLogo: str | None
    awayTeamId: int
    awayTeam: str
    awayTeamLogo: str | None
    kickoffAt: datetime
    status: str
    homeScore: int | None
    awayScore: int | None
    updatedAt: datetime


def _upsert_parameters(match: Mapping[str, object]) -> dict[str, object]:
    # A missing field is sent as NULL, as JavaScript sends `undefined`; NOT NULL columns then
    # refuse the whole batch. kickoffAt may be an ISO string (PostgreSQL converts it) or a datetime.
    return {field: match.get(field) for field in UPSERT_FIELDS}


def upsert_matches(database: Database, matches: Sequence[Mapping[str, object]]) -> int:
    """Inserts new fixtures and updates existing ones (matched on provider + external id).

    One transaction: if any match is refused, none is written. Returns the number of matches
    given (not the number of rows changed), like Express. An empty list opens no connection.
    """
    if len(matches) == 0:
        return 0
    with database.transaction() as connection:
        for match in matches:  # one statement per match, in order, as Express sends them
            connection.execute(UPSERT_MATCH, _upsert_parameters(match))
    return len(matches)


def find_matches_by_season(database: Database, provider: str, league_id: int, season: int) -> list[Match]:
    """The season's matches for one provider and league, by kickoff time, then id."""
    with database.connect() as connection:
        rows = connection.execute(
            FIND_MATCHES_BY_SEASON, {"provider": provider, "league_id": league_id, "season": season}
        ).mappings()
        return [cast(Match, dict(row)) for row in rows]


def find_match_by_id(database: Database, match_id: int) -> Match | None:
    with database.connect() as connection:
        row = connection.execute(FIND_MATCH_BY_ID, {"id": match_id}).mappings().first()
    return cast(Match, dict(row)) if row is not None else None


def get_last_synced_at(database: Database, provider: str, league_id: int, season: int) -> datetime | None:
    """When was this provider, league and season last synced? None if it has no matches."""
    with database.connect() as connection:
        value = connection.execute(
            GET_LAST_SYNCED_AT, {"provider": provider, "league_id": league_id, "season": season}
        ).scalar_one()
    return cast(datetime | None, value)
