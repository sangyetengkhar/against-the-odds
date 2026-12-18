"""Match listing, details and analysis: a port of server/src/controllers/matchController.js.

The season always comes through the football service first (as in Express), so a listing, a
match or an analysis is as current as the cache allows, and the service's errors (503 or 429
when nothing is cached) reach the client. Single matches are read by id from the database,
whatever their provider (an Express quirk kept: an old row of another provider can still be
shown and analysed, with statistics from its own provider, competition and season only).
"""

from typing import Any, Final

from app.db.engine import Database
from app.errors import AppError
from app.football.service import FootballService
from app.js_compat import trim
from app.matches import repository as matches_repository
from app.matches.repository import Match
from app.prediction.engine import predict_match

UPCOMING_STATUSES: Final = frozenset({"TBD", "NS", "PST"})
FINISHED_STATUSES: Final = frozenset({"FT", "AET", "PEN", "AWD", "WO", "CANC", "ABD"})
MATCH_NOT_FOUND_MESSAGE: Final = "Match not found"


def _utf16_order(text: str) -> bytes:
    # Array#sort compares UTF-16 code units; big-endian UTF-16 bytes sort the same way.
    return text.encode("utf-16-be", "surrogatepass")


def _keeps(match: Match, status: str, team: str, round_: str) -> bool:
    if status == "upcoming" and match["status"] not in UPCOMING_STATUSES:
        return False
    if status == "finished" and match["status"] not in FINISHED_STATUSES:
        return False
    if status == "live" and (match["status"] in UPCOMING_STATUSES or match["status"] in FINISHED_STATUSES):
        return False
    if team and team not in f"{match['homeTeam']} {match['awayTeam']}".lower():
        return False
    return not (round_ and match["round"] != round_)


def list_matches(
    football: FootballService, *, status: str | None, team: str | None, round_: str | None
) -> tuple[list[Match], dict[str, Any]]:
    """GET /api/matches?status=upcoming|live|finished|all&team=<text>&round=<text>.

    Parameters are read as Express reads them: an empty value means "not given", any other
    status than upcoming, live or finished means all, the team is a case-insensitive part of
    "<home> <away>" and the round must match exactly (after trimming).
    """
    season = football.get_season_matches()
    matches: list[Match] = season["matches"]
    status_filter = (status or "all").lower()
    team_filter = trim(team or "").lower()
    round_filter = trim(round_ or "")

    filtered = [match for match in matches if _keeps(match, status_filter, team_filter, round_filter)]
    if status_filter == "finished":
        filtered.reverse()  # results most recent first; everything else soonest first

    rounds = list(dict.fromkeys(match["round"] for match in matches if match["round"]))
    teams = sorted(
        dict.fromkeys(name for match in matches for name in (match["homeTeam"], match["awayTeam"])),
        key=_utf16_order,
    )
    return filtered, {**season["meta"], "total": len(filtered), "rounds": rounds, "teams": teams}


def _match_or_404(database: Database, match_id: int) -> Match:
    match = matches_repository.find_match_by_id(database, match_id)
    if match is None:
        raise AppError(404, MATCH_NOT_FOUND_MESSAGE)
    return match


def get_match(football: FootballService, database: Database, match_id: int) -> tuple[Match, dict[str, Any]]:
    """GET /api/matches/:id. The season is refreshed first, so the score shown is current."""
    meta: dict[str, Any] = football.get_season_matches()["meta"]
    return _match_or_404(database, match_id), meta


def get_match_analysis(
    football: FootballService, database: Database, match_id: int
) -> tuple[dict[str, Any], dict[str, Any]]:
    """GET /api/matches/:id/analysis: the statistical forecast for one match."""
    season = football.get_season_matches()
    match = _match_or_404(database, match_id)

    # Team statistics only ever use matches from the same provider, competition and season.
    active = football.active_scope()
    same_scope = (
        match["provider"] == active["provider"]
        and match["leagueId"] == active["leagueId"]
        and match["season"] == active["season"]
    )
    season_matches = (
        season["matches"]
        if same_scope
        else matches_repository.find_matches_by_season(database, match["provider"], match["leagueId"], match["season"])
    )

    head_to_head = football.get_head_to_head(match, season_matches)
    analysis = predict_match(match, season_matches, head_to_head["matches"])  # type: ignore[arg-type]
    return {"match": match, "analysis": analysis}, {**season["meta"], "headToHeadSource": head_to_head["source"]}
