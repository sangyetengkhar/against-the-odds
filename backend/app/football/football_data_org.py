"""The football-data.org (API v4) provider: a port of providers/footballDataOrg.js.

Endpoints (both on the free plan):
  GET /competitions/{code}/matches?season=YYYY   every match of the season (1 request)
  GET /matches/{id}/head2head?limit=N            previous meetings of the two teams

Authentication is the X-Auth-Token header; the token stays on the server and never appears
in errors or logs. Responses are read the way the JavaScript reads them: a missing property
is None (`undefined`), and values are tested for JavaScript truthiness.

Where the JavaScript would throw a TypeError on malformed data (a null `score`, a team name
that is not text, a `matches` value that is not a list, a head-to-head body that is null),
the request fails here too, with "football-data.org returned match data in an unexpected
format" instead of the raw TypeError text.
"""

import re
import time
from collections.abc import Callable, Mapping
from typing import Any, Final
from urllib.parse import quote, urlencode

import httpx2

from app.config import Settings
from app.errors import AppError
from app.football.http import numeric_header, read_json, throttled_get
from app.football.rate_limiter import RateLimiter, RateLimitSnapshot, wall_clock_ms
from app.js_compat import (
    JS_WHITESPACE,
    as_javascript_number,
    is_integer,
    number_from_string,
    template_value,
    trim,
    truthy,
)

PROVIDER_ID: Final = "football-data"
NAME: Final = "football-data.org"
H2H_LIMIT: Final = 20
H2H_RESERVE: Final = 2  # keep 2 requests per minute free for the season sync

# football-data.org status -> the status codes used everywhere else in the app (API-Football style).
STATUS_MAP: Final[Mapping[str, str]] = {
    "SCHEDULED": "TBD",  # date known, exact time not confirmed yet
    "TIMED": "NS",  # exact kickoff time confirmed
    "IN_PLAY": "LIVE",
    "PAUSED": "HT",
    "EXTRA_TIME": "ET",
    "PENALTY_SHOOTOUT": "P",
    "FINISHED": "FT",
    "SUSPENDED": "SUSP",
    "POSTPONED": "PST",
    "CANCELLED": "CANC",
    "AWARDED": "AWD",
}

_TRAILING_FC: Final = re.compile(f"[{re.escape(JS_WHITESPACE)}]+A?FC\\Z")
# encodeURIComponent leaves these unescaped (besides letters, digits and _.-).
_URI_COMPONENT_SAFE: Final = "!~*'()"

type ProviderMatch = dict[str, Any]


class MalformedMatchDataError(Exception):
    """The provider sent data the JavaScript could not have read either (it would throw)."""


def _get(value: object, key: str) -> Any:
    """value?.[key]: None for anything that is not an object, or a missing key."""
    return value.get(key) if isinstance(value, dict) else None


def map_status(status: object, duration: object = None) -> str:
    mapped = STATUS_MAP.get(status, "TBD") if isinstance(status, str) else "TBD"
    if mapped == "FT" and duration == "EXTRA_TIME":
        return "AET"
    if mapped == "FT" and duration == "PENALTY_SHOOTOUT":
        return "PEN"
    return mapped


def display_team_name(team: object) -> str:
    """'Arsenal FC' -> 'Arsenal', 'Hull City AFC' -> 'Hull City'. Prefixes such as 'AFC Bournemouth' stay."""
    name = _get(team, "name")
    if not truthy(name):
        name = _get(team, "shortName")
    if not truthy(name):
        name = ""
    if not isinstance(name, str):
        raise MalformedMatchDataError  # JavaScript: name.replace is not a function
    return trim(_TRAILING_FC.sub("", name, count=1))


def _goals(value: object) -> int | float | None:
    return as_javascript_number(value) if is_integer(value) else None


def _final_score(score: object) -> tuple[int | float | None, int | float | None]:
    """Goals at the end of play. In shoot-outs fullTime includes the penalties, so use regular + extra time."""
    regular = _get(score, "regularTime")
    if _get(score, "duration") == "PENALTY_SHOOTOUT" and truthy(regular):
        home, away = _goals(_get(regular, "home")), _goals(_get(regular, "away"))
        if home is None or away is None:
            return None, None
        extra = _get(score, "extraTime")
        extra_home, extra_away = _goals(_get(extra, "home")), _goals(_get(extra, "away"))
        return home + (extra_home if extra_home is not None else 0), away + (
            extra_away if extra_away is not None else 0
        )
    full_time = _get(score, "fullTime")
    return _goals(_get(full_time, "home")), _goals(_get(full_time, "away"))


def _string(value: object) -> str:
    """String(value) for the JSON values a startDate could hold."""
    if isinstance(value, dict):
        return "[object Object]"
    if isinstance(value, list):
        return ",".join("" if item is None else _string(item) for item in value)
    return value if isinstance(value, str) else template_value(value)


def _season_from_start_date(item: object) -> int | float | None:
    # Number(String(item.season?.startDate || '').slice(0, 4)) || null
    start = _get(_get(item, "season"), "startDate")
    year = number_from_string(_string(start if truthy(start) else "")[:4])
    return as_javascript_number(year) if truthy(year) else None


def normalise_match(item: object, fallback_competition: object = None) -> ProviderMatch | None:
    """One football-data.org match in the app's internal shape, or None when a team is not known yet."""
    home_team, away_team = _get(item, "homeTeam"), _get(item, "awayTeam")
    if not truthy(_get(home_team, "id")) or not truthy(_get(away_team, "id")):
        return None  # an undecided cup tie: without both team ids it cannot be stored or analysed
    if isinstance(item, dict) and "score" in item and item["score"] is None:
        raise MalformedMatchDataError  # JavaScript: cannot read properties of null (reading 'duration')
    competition = _get(item, "competition")
    if not truthy(competition):
        competition = fallback_competition if fallback_competition is not None else {}
    home_score, away_score = _final_score(_get(item, "score"))
    matchday, venue = _get(item, "matchday"), _get(item, "venue")
    return {
        "provider": PROVIDER_ID,
        "externalMatchId": _get(item, "id"),
        "leagueId": _get(competition, "id"),
        "season": _season_from_start_date(item),
        "competition": _get(competition, "name"),
        "competitionLogo": _get(competition, "emblem") if truthy(_get(competition, "emblem")) else None,
        "round": f"Matchday {template_value(matchday)}" if is_integer(matchday) else None,
        "venue": trim(venue) if isinstance(venue, str) and trim(venue) else None,  # not sent on the free plan
        "homeTeamId": _get(home_team, "id"),
        "homeTeam": display_team_name(home_team),
        "homeTeamLogo": _get(home_team, "crest") if truthy(_get(home_team, "crest")) else None,
        "awayTeamId": _get(away_team, "id"),
        "awayTeam": display_team_name(away_team),
        "awayTeamLogo": _get(away_team, "crest") if truthy(_get(away_team, "crest")) else None,
        "kickoffAt": _get(item, "utcDate"),
        "status": map_status(_get(item, "status"), _get(_get(item, "score"), "duration")),
        "homeScore": home_score,
        "awayScore": away_score,
    }


def _same_number(a: object, b: object) -> bool:
    """a === b for the numbers compared here (booleans are never numbers)."""
    return isinstance(a, int | float) and not isinstance(a, bool) and a == b


def _unexpected_format() -> AppError:
    return AppError(503, f"{NAME} returned match data in an unexpected format")


def _match_items(body: object) -> list[Any]:
    # (body.matches || []): a missing or falsy value means no matches; anything else must be a list.
    items = _get(body, "matches")
    if not truthy(items):
        return []
    if not isinstance(items, list):
        raise _unexpected_format()  # JavaScript: body.matches.map is not a function
    return items


def _normalise_all(items: list[Any], fallback_competition: object = None) -> list[ProviderMatch]:
    try:
        normalised = [normalise_match(item, fallback_competition) for item in items]
    except MalformedMatchDataError:
        raise _unexpected_format() from None
    return [match for match in normalised if match is not None]


class FootballDataProvider:
    id: Final = PROVIDER_ID
    name: Final = NAME
    url: Final = "https://www.football-data.org"
    attribution: Final = "Football data provided by the Football-Data.org API"

    def __init__(
        self,
        settings: Settings,
        client: httpx2.Client,
        *,
        clock: Callable[[], float] = wall_clock_ms,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._token = settings.football_data_org_token
        self._base_url = settings.football_data_org_base_url
        self._competition = settings.football_competition
        self._competition_id = settings.football_competition_id
        self._client = client
        self._monotonic = monotonic
        # The provider's only mutable state; the limiter locks every method.
        self._limiter = RateLimiter(settings.football_data_org_requests_per_minute, now=clock)

    def __repr__(self) -> str:
        return f"FootballDataProvider(competition={self._competition!r}, configured={self.is_configured()})"

    def is_configured(self) -> bool:
        return self._token is not None and self._token.get_secret_value() != ""

    def missing_config_message(self) -> str:
        return f"{NAME} is not configured on the server (FOOTBALL_DATA_ORG_TOKEN is missing)"

    def active_competition(self, season: int) -> dict[str, Any]:
        """Which league/season rows in the database belong to this provider's competition."""
        return {"leagueId": self._competition_id, "code": self._competition, "season": season}

    def quota(self) -> RateLimitSnapshot:
        return self._limiter.snapshot()

    def _api_get(self, path: str, params: Mapping[str, object], *, reserve: int = 0) -> Any:
        """One throttled request, with football-data.org's error format turned into AppErrors."""
        base = self._base_url.removesuffix("/")
        url = f"{base}{path}?{urlencode({key: template_value(value) for key, value in params.items()})}"
        token = self._token.get_secret_value() if self._token is not None else ""
        response = throttled_get(
            self._client,
            url,
            headers={"X-Auth-Token": token},
            limiter=self._limiter,
            provider_name=NAME,
            reserve=reserve,
            monotonic=self._monotonic,
        )

        reset_seconds = numeric_header(response, "x-requestcounter-reset")
        self._limiter.update_from_provider(
            remaining=numeric_header(response, "x-requests-available-minute"), reset_seconds=reset_seconds
        )

        if response.status == 429:
            self._limiter.block_for(
                reset_seconds if reset_seconds is not None and truthy(reset_seconds) and reset_seconds <= 120 else 60
            )
            raise AppError(
                429,
                f"{NAME} rate limit reached. Please try again in a minute",
                retry_after_seconds=self._limiter.retry_after_seconds(),
            )

        body = read_json(response, NAME)
        if not response.ok:
            message = _get(body, "message")
            detail = message if isinstance(message, str) else f"HTTP {response.status}"
            if response.status == 403:
                raise AppError(503, f"{NAME} refused access: {detail}")
            if response.status in (400, 401):
                raise AppError(503, f"{NAME} rejected the request: {detail}")
            if response.status == 404:
                raise AppError(503, f"{NAME} could not find the requested data: {detail}")
            raise AppError(503, f"{NAME} returned HTTP {response.status}")
        return body

    def fetch_season(self, season: int) -> list[ProviderMatch]:
        """Every match of the configured competition and season, normalised."""
        competition, competition_id = self._competition, self._competition_id
        body = self._api_get(
            f"/competitions/{quote(competition, safe=_URI_COMPONENT_SAFE)}/matches", {"season": season}
        )
        returned_id = _get(_get(body, "competition"), "id")
        if not _same_number(returned_id, competition_id):
            shown = "unknown" if returned_id is None else _string(returned_id)
            raise AppError(
                503,
                f"{NAME} returned competition {shown} for code {competition}; expected {competition_id}. "
                "Check FOOTBALL_COMPETITION_ID",
            )
        matches = _normalise_all(_match_items(body), body["competition"])
        # Never store a different season under the configured one (e.g. if a filter were ignored).
        wrong_season = next((match for match in matches if not _same_number(match["season"], season)), None)
        if wrong_season is not None:
            raise AppError(
                503, f"{NAME} returned season {template_value(wrong_season['season'])} when {season} was requested"
            )
        return matches

    def fetch_head_to_head(self, match: Mapping[str, Any]) -> list[ProviderMatch]:
        """Previous meetings of the two teams, from the individual match records only.

        The response's `aggregates` totals are ignored: they were found to be unreliable.
        """
        body = self._api_get(
            f"/matches/{template_value(match['externalMatchId'])}/head2head", {"limit": H2H_LIMIT}, reserve=H2H_RESERVE
        )
        if body is None:
            raise _unexpected_format()  # JavaScript: cannot read properties of null (reading 'matches')
        return _normalise_all(_match_items(body))
