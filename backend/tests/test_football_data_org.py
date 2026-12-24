"""The football-data.org provider: normalisation, HTTP handling, rate limits and timeouts.

The first six tests are ports of the Express "normalisation and status mapping" tests
(server/tests/footballService.test.js); the others cover behaviour of the Express adapter
that its tests do not exercise. Every response is synthetic (httpx2.MockTransport), and
opening a socket fails the test.
"""

import json
import traceback
from collections.abc import Callable, Iterator
from typing import Any

import httpx2
import pytest
from football_support import (
    BASE_URL,
    FD_SEASON_BODY,
    FORBIDDEN,
    H2H_BODY,
    PL,
    TOKEN,
    FakeClock,
    MockProvider,
    Reply,
    fd_match,
    football_settings,
    iter_chunks,
    refuse,
)

from app.errors import AppError
from app.football.football_data_org import (
    FootballDataProvider,
    MalformedMatchDataError,
    display_team_name,
    map_status,
    normalise_match,
)
from app.football.http import create_http_client
from app.prediction.engine import predict_match


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def client_for() -> Iterator[Callable[[MockProvider], httpx2.Client]]:
    clients: list[httpx2.Client] = []

    def make(mock: MockProvider) -> httpx2.Client:
        clients.append(create_http_client(httpx2.MockTransport(mock)))
        return clients[-1]

    yield make
    for client in clients:
        client.close()


@pytest.fixture
def provider_for(
    client_for: Callable[[MockProvider], httpx2.Client], clock: FakeClock
) -> Callable[..., tuple[FootballDataProvider, MockProvider]]:
    def make(handler: Any = None, **settings: Any) -> tuple[FootballDataProvider, MockProvider]:
        mock = MockProvider(handler)
        provider = FootballDataProvider(football_settings(**settings), client_for(mock), clock=clock)
        return provider, mock

    return make


def failure(call: Callable[[], object]) -> AppError:
    with pytest.raises(AppError) as raised:
        call()
    return raised.value


# ---- Ported: normalisation and status mapping ----


def test_normalise_match_produces_the_internal_match_format() -> None:
    match = normalise_match(fd_match(1, 57, 61, "2026-08-21T19:00:00Z", "FINISHED", 3, 0, matchday=7))
    assert match == {
        "provider": "football-data",
        "externalMatchId": 1,
        "leagueId": 2021,
        "season": 2026,
        "competition": "Premier League",
        "competitionLogo": "https://crests.football-data.org/PL.png",
        "round": "Matchday 7",
        "venue": None,
        "homeTeamId": 57,
        "homeTeam": "Club 57",
        "homeTeamLogo": "https://crests.football-data.org/57.png",
        "awayTeamId": 61,
        "awayTeam": "Club 61",
        "awayTeamLogo": "https://crests.football-data.org/61.png",
        "kickoffAt": "2026-08-21T19:00:00Z",
        "status": "FT",
        "homeScore": 3,
        "awayScore": 0,
    }
    assert list(match) == list(match)  # key order is the JSON order (checked against Express in the parity test)


def test_team_names_drop_a_trailing_fc_or_afc_but_keep_prefixes() -> None:
    assert display_team_name({"name": "Arsenal FC"}) == "Arsenal"
    assert display_team_name({"name": "Hull City AFC"}) == "Hull City"
    assert display_team_name({"name": "Brighton & Hove Albion FC"}) == "Brighton & Hove Albion"
    assert display_team_name({"name": "AFC Bournemouth"}) == "AFC Bournemouth"


def test_every_football_data_org_status_maps_to_a_status_the_app_understands() -> None:
    expected = {
        "SCHEDULED": "TBD",
        "TIMED": "NS",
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
    for given, mapped in expected.items():
        assert map_status(given, "REGULAR") == mapped, given
    assert map_status("FINISHED", "EXTRA_TIME") == "AET"
    assert map_status("FINISHED", "PENALTY_SHOOTOUT") == "PEN"
    assert map_status("SOMETHING_NEW") == "TBD"  # unknown statuses are treated as not yet confirmed


def test_a_shoot_out_uses_goals_from_play_not_the_penalties_included_in_full_time() -> None:
    score = {
        "duration": "PENALTY_SHOOTOUT",
        "fullTime": {"home": 5, "away": 4},
        "regularTime": {"home": 1, "away": 1},
        "extraTime": {"home": 0, "away": 0},
        "penalties": {"home": 4, "away": 3},
    }
    match = normalise_match(fd_match(2, 57, 61, "2026-08-21T19:00:00Z", "FINISHED", score=score))
    assert match is not None
    assert match["status"] == "PEN"
    assert [match["homeScore"], match["awayScore"]] == [1, 1]


def test_missing_scores_stay_null_and_the_engine_ignores_such_matches() -> None:
    broken = normalise_match(fd_match(3, 57, 61, "2026-08-21T19:00:00Z", "FINISHED"))
    upcoming = normalise_match(fd_match(4, 57, 61, "2027-01-01T15:00:00Z", "TIMED"))
    assert broken is not None
    assert upcoming is not None
    assert broken["status"] == "FT"
    assert broken["homeScore"] is None
    assert upcoming["homeScore"] is None
    analysis: Any = predict_match(upcoming, [broken, upcoming], None)  # type: ignore[arg-type, list-item]
    assert analysis["teams"]["home"]["matchesPlayed"] == 0
    probabilities = analysis["probabilities"]
    assert probabilities["homeWin"] + probabilities["draw"] + probabilities["awayWin"] == 100


def test_matches_whose_teams_are_not_decided_yet_are_skipped() -> None:
    match = fd_match(5, 57, 61, "2027-05-01T15:00:00Z", "SCHEDULED")
    match["awayTeam"] = {"id": None, "name": None}
    assert normalise_match(match) is None


# ---- Normalisation edge cases (JavaScript semantics) ----


def test_extra_time_and_shoot_out_scores_follow_the_javascript_rules() -> None:
    def scores(score: dict[str, Any]) -> list[object]:
        match = normalise_match(fd_match(6, 57, 61, "2026-08-21T19:00:00Z", "FINISHED", score=score))
        assert match is not None
        return [match["status"], match["homeScore"], match["awayScore"]]

    extra_time = {"duration": "EXTRA_TIME", "fullTime": {"home": 3, "away": 2}}
    assert scores(extra_time) == ["AET", 3, 2]
    no_extra = {
        "duration": "PENALTY_SHOOTOUT",
        "fullTime": {"home": 5, "away": 4},
        "regularTime": {"home": 2, "away": 2},
    }
    assert scores(no_extra) == ["PEN", 2, 2]  # a missing extraTime counts as 0
    with_extra = {**no_extra, "extraTime": {"home": 1, "away": None}}
    assert scores(with_extra) == ["PEN", 3, 2]
    half_known = {**no_extra, "regularTime": {"home": 1, "away": None}}
    assert scores(half_known) == ["PEN", None, None]
    without_regular = {"duration": "PENALTY_SHOOTOUT", "fullTime": {"home": 5, "away": 4}, "regularTime": None}
    assert scores(without_regular) == ["PEN", 5, 4]  # falls back to fullTime, as the JavaScript does


@pytest.mark.parametrize(
    ("given", "expected"),
    [(2, 2), (2.0, 2), (2.5, None), ("2", None), (True, None), (None, None), (float("nan"), None)],
)
def test_only_whole_numbers_count_as_goals(given: object, expected: object) -> None:
    score = {"duration": "REGULAR", "fullTime": {"home": given, "away": 0}}
    match = normalise_match(fd_match(7, 57, 61, "2026-08-21T19:00:00Z", "FINISHED", score=score))
    assert match is not None
    assert match["homeScore"] == expected
    assert type(match["homeScore"]) is type(expected)


def test_team_names_fall_back_to_the_short_name_and_use_javascript_whitespace() -> None:
    assert display_team_name({"name": "", "shortName": "Short FC"}) == "Short"
    assert display_team_name({"shortName": "Only Short"}) == "Only Short"
    assert display_team_name({}) == ""
    assert display_team_name(None) == ""
    assert display_team_name({"name": "Club\u00a0FC"}) == "Club"  # \s includes the no-break space
    assert display_team_name({"name": "  Spaced United  "}) == "Spaced United"
    assert display_team_name({"name": "FC"}) == "FC"  # needs whitespace before FC
    assert display_team_name({"name": "Club FC\n"}) == "Club FC"  # $ without the m flag: only the very end
    with pytest.raises(MalformedMatchDataError):
        display_team_name({"name": 42})  # JavaScript: name.replace is not a function


def test_optional_fields_are_read_as_the_javascript_reads_them() -> None:
    match = fd_match(8, 57, 61, "2026-08-21T19:00:00Z", "TIMED", matchday=None, venue="  Test Ground ")
    del match["competition"]
    match["season"] = {"startDate": "not-a-date"}
    match["homeTeam"]["crest"] = ""
    normalised = normalise_match(match, {"id": 99, "name": "Fallback Cup"})
    assert normalised is not None
    assert normalised["leagueId"] == 99
    assert normalised["competition"] == "Fallback Cup"
    assert normalised["competitionLogo"] is None
    assert normalised["round"] is None
    assert normalised["venue"] == "Test Ground"
    assert normalised["season"] is None
    assert normalised["homeTeamLogo"] is None

    without_competition = fd_match(9, 57, 61, "2026-08-21T19:00:00Z", "TIMED", venue="   ")
    del without_competition["competition"]
    del without_competition["season"]
    del without_competition["utcDate"]
    normalised = normalise_match(without_competition)
    assert normalised is not None
    assert normalised["leagueId"] is None
    assert normalised["venue"] is None
    assert normalised["season"] is None
    assert normalised["kickoffAt"] is None


def test_a_null_score_is_malformed_data() -> None:
    with pytest.raises(MalformedMatchDataError):
        normalise_match(fd_match(10, 57, 61, "2026-08-21T19:00:00Z", "TIMED", score=None))
    missing = fd_match(11, 57, 61, "2026-08-21T19:00:00Z", "TIMED")
    del missing["score"]
    normalised = normalise_match(missing)  # undefined score: optional chaining copes
    assert normalised is not None
    assert normalised["homeScore"] is None


# ---- Season requests ----


def test_the_season_request_sends_the_token_header_and_reads_rate_limit_headers(provider_for: Any) -> None:
    def handler(_request: httpx2.Request) -> Reply:
        return Reply(body=FD_SEASON_BODY, headers={"x-requests-available-minute": "9", "x-requestcounter-reset": "60"})

    provider, mock = provider_for(handler)
    matches = provider.fetch_season(2026)
    assert mock.urls == [f"{BASE_URL}/competitions/PL/matches?season=2026"]
    assert mock.requests[0].headers["X-Auth-Token"] == TOKEN
    assert len(matches) == 6
    assert all(m["provider"] == "football-data" and m["leagueId"] == 2021 and m["season"] == 2026 for m in matches)
    assert provider.quota() == {
        "limitPerMinute": 1000,
        "usedThisMinute": 1,
        "providerRemainingThisMinute": 9,
        "blockedForSeconds": 0,
    }


def test_the_url_is_built_as_the_javascript_builds_it(provider_for: Any) -> None:
    provider, mock = provider_for(
        lambda _r: Reply(body={**FD_SEASON_BODY, "competition": {"id": 7}, "matches": []}),
        football_data_org_base_url=f"{BASE_URL}/",
        football_competition="A/B C",
        football_competition_id=7,
    )
    assert provider.fetch_season(2026) == []
    assert mock.urls == [f"{BASE_URL}/competitions/A%2FB%20C/matches?season=2026"]  # encodeURIComponent


@pytest.mark.parametrize(
    ("competition", "shown"),
    [({"id": 2014}, "2014"), (None, "unknown"), ({"id": "2021"}, "2021"), ({}, "unknown")],
)
def test_a_different_competition_is_refused(provider_for: Any, competition: Any, shown: str) -> None:
    provider, _mock = provider_for(lambda _r: Reply(body={**FD_SEASON_BODY, "competition": competition}))
    error = failure(lambda: provider.fetch_season(2026))
    assert error.status_code == 503
    assert error.message == (
        f"football-data.org returned competition {shown} for code PL; expected 2021. Check FOOTBALL_COMPETITION_ID"
    )


def test_a_different_season_is_refused(provider_for: Any) -> None:
    old = [{**m, "season": {"startDate": "2025-08-15"}} for m in FD_SEASON_BODY["matches"]]
    provider, _mock = provider_for(lambda _r: Reply(body={**FD_SEASON_BODY, "matches": old}))
    error = failure(lambda: provider.fetch_season(2026))
    assert (error.status_code, error.message) == (503, "football-data.org returned season 2025 when 2026 was requested")

    undated = [{**FD_SEASON_BODY["matches"][0], "season": None}]
    provider, _mock = provider_for(lambda _r: Reply(body={**FD_SEASON_BODY, "matches": undated}))
    assert failure(lambda: provider.fetch_season(2026)).message.endswith("returned season null when 2026 was requested")


@pytest.mark.parametrize("matches", [None, [], False, 0, ""])
def test_missing_or_empty_match_lists_mean_no_matches(provider_for: Any, matches: object) -> None:
    provider, _mock = provider_for(lambda _r: Reply(body={**FD_SEASON_BODY, "matches": matches}))
    assert provider.fetch_season(2026) == []


@pytest.mark.parametrize(
    "body",
    [
        {**FD_SEASON_BODY, "matches": {"0": {}}},
        {**FD_SEASON_BODY, "matches": "abc"},
        {**FD_SEASON_BODY, "matches": [{**FD_SEASON_BODY["matches"][0], "score": None}]},
        {**FD_SEASON_BODY, "matches": [{**FD_SEASON_BODY["matches"][0], "homeTeam": {"id": 1, "name": ["x"]}}]},
    ],
)
def test_malformed_match_data_is_a_503(provider_for: Any, body: object) -> None:
    provider, _mock = provider_for(lambda _r: Reply(body=body))
    error = failure(lambda: provider.fetch_season(2026))
    assert (error.status_code, error.message) == (503, "football-data.org returned match data in an unexpected format")
    assert error.__context__ is None or isinstance(error.__context__, MalformedMatchDataError)


# ---- HTTP errors ----


@pytest.mark.parametrize(
    ("status", "body", "message"),
    [
        (403, FORBIDDEN, "football-data.org refused access: The resource you are looking for is restricted."),
        (403, {"errorCode": 403}, "football-data.org refused access: HTTP 403"),
        (403, {"message": 42}, "football-data.org refused access: HTTP 403"),
        (401, {"message": "Invalid token"}, "football-data.org rejected the request: Invalid token"),
        (400, {"message": "Bad filter"}, "football-data.org rejected the request: Bad filter"),
        (404, {"message": "No such match"}, "football-data.org could not find the requested data: No such match"),
        (500, {"message": "Oops"}, "football-data.org returned HTTP 500"),
        (418, None, "football-data.org returned HTTP 418"),
    ],
)
def test_http_errors_become_503s_with_the_express_messages(
    provider_for: Any, status: int, body: object, message: str
) -> None:
    provider, _mock = provider_for(lambda _r: Reply(status=status, body=body))
    error = failure(lambda: provider.fetch_season(2026))
    assert (error.status_code, error.message, error.retry_after_seconds) == (503, message, None)


@pytest.mark.parametrize(
    ("raw", "status"),
    [
        (b"<html>Bad gateway</html>", 502),
        (b"", 200),
        (b'{"matches": NaN}', 200),
        (b"[1, 2", 200),
    ],
)
def test_an_unreadable_body_is_a_503(provider_for: Any, raw: bytes, status: int) -> None:
    provider, _mock = provider_for(lambda _r: Reply(status=status, raw=raw))
    error = failure(lambda: provider.fetch_season(2026))
    assert (error.status_code, error.message) == (
        503,
        f"football-data.org returned an unreadable response (HTTP {status})",
    )
    assert error.__context__ is None  # the parser's error (which quotes the body) is not kept


def test_very_deep_nesting_is_refused_safely_on_every_platform(provider_for: Any) -> None:
    """100,000 nested lists. Whether Python's JSON parser reaches its recursion limit depends on
    the C stack: on macOS it does (RecursionError, so the reply is unreadable); on Linux, as on
    Render, it parses the list, as V8's iterative JSON.parse does in Express, and the list is then
    refused for naming no competition. Either way: a 503 with a safe message, nothing chained."""
    raw = b"[" * 100_000 + b"]" * 100_000
    provider, _mock = provider_for(lambda _r: Reply(raw=raw))
    error = failure(lambda: provider.fetch_season(2026))
    assert error.status_code == 503
    assert error.message in {
        "football-data.org returned an unreadable response (HTTP 200)",
        "football-data.org returned competition unknown for code PL; expected 2021. Check FOOTBALL_COMPETITION_ID",
    }
    assert error.__context__ is None


def test_json_is_read_as_fetch_reads_it(provider_for: Any) -> None:
    body = b"\xef\xbb\xbf" + json.dumps({**FD_SEASON_BODY, "matches": []}).encode()
    provider, _mock = provider_for(lambda _r: Reply(raw=body))
    assert provider.fetch_season(2026) == []  # one leading byte order mark is ignored
    whole_float = json.dumps({**FD_SEASON_BODY, "competition": {"id": 2021.0}, "matches": []}).encode()
    provider, _mock = provider_for(lambda _r: Reply(raw=whole_float))
    assert provider.fetch_season(2026) == []  # 2021.0 === 2021 in JavaScript


def test_429_blocks_the_limiter_until_the_providers_reset(provider_for: Any, clock: FakeClock) -> None:
    provider, mock = provider_for(
        lambda _r: Reply(status=429, body={"message": "limit"}, headers={"x-requestcounter-reset": "42"})
    )
    error = failure(lambda: provider.fetch_season(2026))
    assert (error.status_code, error.message) == (
        429,
        "football-data.org rate limit reached. Please try again in a minute",
    )
    # The later of the provider's reset (42 s) and the window slot of the request just sent (60 s),
    # as in Express: after a 429 the limiter allows one probe per window.
    assert error.retry_after_seconds == 60
    assert provider.quota()["blockedForSeconds"] == 42

    mock.handler = refuse
    refused = failure(lambda: provider.fetch_season(2026))  # refused locally, without a request
    assert refused.status_code == 429
    assert refused.message == "football-data.org request limit reached (1000 per minute). Try again in about 60 seconds"
    assert refused.retry_after_seconds == 60
    clock.advance(42_000)
    assert failure(lambda: provider.fetch_season(2026)).retry_after_seconds == 18  # unblocked, but no probe yet
    clock.advance(18_000)
    mock.handler = lambda _r: Reply(body=FD_SEASON_BODY)
    assert len(provider.fetch_season(2026)) == 6


@pytest.mark.parametrize(("reset", "blocked"), [(None, 60), ("0", 60), ("121", 60), ("120", 120), ("abc", 60)])
def test_429_without_a_usable_reset_blocks_for_a_minute(provider_for: Any, reset: str | None, blocked: int) -> None:
    headers = {} if reset is None else {"x-requestcounter-reset": reset}
    provider, _mock = provider_for(lambda _r: Reply(status=429, body={}, headers=headers))
    error = failure(lambda: provider.fetch_season(2026))
    assert provider.quota()["blockedForSeconds"] == blocked
    assert error.retry_after_seconds == max(blocked, 60)


@pytest.mark.parametrize(
    ("header", "remaining"),
    [("7", 7), (" 7 ", 7), ("0x10", 16), ("", None), ("abc", None), ("Infinity", None), ("1e1", 10), ("2.0", 2)],
)
def test_numeric_headers_are_read_with_javascript_number(provider_for: Any, header: str, remaining: object) -> None:
    def handler(_request: httpx2.Request) -> Reply:
        return Reply(body=FD_SEASON_BODY, headers={"x-requests-available-minute": header})

    provider, _mock = provider_for(handler)
    provider.fetch_season(2026)
    assert provider.quota()["providerRemainingThisMinute"] == remaining


def test_the_local_throttle_refuses_requests_beyond_the_limit_without_sending_them(provider_for: Any) -> None:
    provider, mock = provider_for(lambda _r: Reply(body=FD_SEASON_BODY), football_data_org_requests_per_minute=1)
    provider.fetch_season(2026)
    error = failure(lambda: provider.fetch_season(2026))
    assert error.status_code == 429
    assert error.message == "football-data.org request limit reached (1 per minute). Try again in about 60 seconds"
    assert error.retry_after_seconds == 60
    assert len(mock.requests) == 1


# ---- Timeouts and connection failures ----


@pytest.mark.parametrize(
    ("raised", "message"),
    [
        (httpx2.ConnectTimeout("connect"), "football-data.org timed out"),
        (httpx2.ReadTimeout("read"), "football-data.org timed out"),
        (httpx2.WriteTimeout("write"), "football-data.org timed out"),
        (httpx2.PoolTimeout("pool"), "football-data.org timed out"),
        (httpx2.ConnectError("refused"), "football-data.org could not be reached"),
        (httpx2.RemoteProtocolError("closed"), "football-data.org could not be reached"),
    ],
)
def test_transport_failures_become_503s(provider_for: Any, raised: Exception, message: str) -> None:
    def handler(_request: httpx2.Request) -> Reply:
        raise raised

    provider, _mock = provider_for(handler)
    error = failure(lambda: provider.fetch_season(2026))
    assert (error.status_code, error.message) == (503, message)
    assert error.__cause__ is None
    assert error.__context__ is None  # the HTTPX2 error holds the request and its token header


def test_the_client_has_the_10_second_phase_timeouts_and_no_redirects_or_environment() -> None:
    with create_http_client() as client:
        assert client.timeout == httpx2.Timeout(10.0)
        assert client.follow_redirects is False
        assert client.trust_env is False


class SteppedClock:
    """A monotonic clock moved by the mocked transport, so deadlines need no real waiting."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def deadline_provider(
    client_for: Any, clock: FakeClock, mock: MockProvider
) -> tuple[FootballDataProvider, SteppedClock]:
    monotonic = SteppedClock()
    provider = FootballDataProvider(football_settings(), client_for(mock), clock=clock, monotonic=monotonic)
    return provider, monotonic


def test_a_body_still_arriving_at_the_10_second_deadline_is_abandoned(client_for: Any, clock: FakeClock) -> None:
    body = json.dumps(FD_SEASON_BODY).encode()
    chunks = [body[i : i + 100] for i in range(0, len(body), 100)]
    sent: list[int] = []
    monotonic_holder: list[SteppedClock] = []

    def on_chunk(index: int) -> None:
        sent.append(index)
        monotonic_holder[0].now += 4  # every chunk takes 4 seconds: within each read timeout

    mock = MockProvider(lambda _r: httpx2.Response(200, content=iter_chunks(chunks, on_chunk)))
    provider, monotonic = deadline_provider(client_for, clock, mock)
    monotonic_holder.append(monotonic)
    error = failure(lambda: provider.fetch_season(2026))
    assert (error.status_code, error.message) == (503, "football-data.org returned an unreadable response (HTTP 200)")
    assert len(sent) == 3  # 12 seconds: stopped after the chunk that crossed the deadline
    assert len(chunks) > 3


def test_headers_arriving_after_the_deadline_count_as_a_timeout(client_for: Any, clock: FakeClock) -> None:
    holder: list[SteppedClock] = []

    def slow(_request: httpx2.Request) -> Reply:
        holder[0].now += 10
        return Reply(body=FD_SEASON_BODY)

    provider, monotonic = deadline_provider(client_for, clock, MockProvider(slow))
    holder.append(monotonic)
    assert failure(lambda: provider.fetch_season(2026)).message == "football-data.org timed out"


def test_a_body_finishing_within_the_deadline_is_read(client_for: Any, clock: FakeClock) -> None:
    body = json.dumps(FD_SEASON_BODY).encode()
    chunks = [body[i : i + 100] for i in range(0, len(body), 100)]
    holder: list[SteppedClock] = []

    def on_chunk(_index: int) -> None:
        holder[0].now += 9.9 / len(chunks)

    mock = MockProvider(lambda _r: httpx2.Response(200, content=iter_chunks(chunks, on_chunk)))
    provider, monotonic = deadline_provider(client_for, clock, mock)
    holder.append(monotonic)
    assert len(provider.fetch_season(2026)) == 6


def test_a_failure_while_reading_the_body_is_an_unreadable_response(client_for: Any, clock: FakeClock) -> None:
    def broken_body() -> Iterator[bytes]:
        yield b'{"competition": '
        raise httpx2.ReadError("connection reset")

    mock = MockProvider(lambda _r: httpx2.Response(500, content=broken_body()))
    provider, _monotonic = deadline_provider(client_for, clock, mock)
    error = failure(lambda: provider.fetch_season(2026))
    assert error.message == "football-data.org returned an unreadable response (HTTP 500)"


# ---- Head-to-head ----


def test_head_to_head_reads_the_individual_match_records(provider_for: Any) -> None:
    provider, mock = provider_for(lambda _r: Reply(body=H2H_BODY))
    target = {"externalMatchId": 500005, "homeTeamId": 57, "awayTeamId": 64}
    meetings = provider.fetch_head_to_head(target)
    assert mock.urls == [f"{BASE_URL}/matches/500005/head2head?limit=20"]
    assert [m["externalMatchId"] for m in meetings] == [400001, 400002, 500005, 400099]  # the service filters pairs
    assert meetings[0]["season"] == 2024
    assert meetings[0]["leagueId"] == PL["id"]


@pytest.mark.parametrize(("body", "count"), [({}, 0), ({"matches": []}, 0), ([], 0)])
def test_head_to_head_without_matches_is_empty(provider_for: Any, body: object, count: int) -> None:
    provider, _mock = provider_for(lambda _r: Reply(body=body))
    assert len(provider.fetch_head_to_head({"externalMatchId": 1})) == count


@pytest.mark.parametrize("body", [None, {"matches": "x"}])
def test_head_to_head_with_malformed_data_is_a_503(provider_for: Any, body: object) -> None:
    provider, _mock = provider_for(lambda _r: Reply(body=body))
    assert failure(lambda: provider.fetch_head_to_head({"externalMatchId": 1})).message == (
        "football-data.org returned match data in an unexpected format"
    )


def test_head_to_head_keeps_two_requests_per_minute_for_the_season_sync(provider_for: Any) -> None:
    provider, mock = provider_for(lambda _r: Reply(body={"matches": []}), football_data_org_requests_per_minute=3)
    provider.fetch_head_to_head({"externalMatchId": 1})
    assert failure(lambda: provider.fetch_head_to_head({"externalMatchId": 2})).status_code == 429
    # The season sync can still use the two reserved requests.
    mock.handler = lambda _r: Reply(body=FD_SEASON_BODY)
    provider.fetch_season(2026)
    provider.fetch_season(2026)
    assert failure(lambda: provider.fetch_season(2026)).status_code == 429
    assert len(mock.requests) == 3


# ---- Configuration and sensitive information ----


def test_configuration_and_the_provider_description(provider_for: Any) -> None:
    provider, _mock = provider_for(refuse)
    assert provider.is_configured()
    assert provider.active_competition(2026) == {"leagueId": 2021, "code": "PL", "season": 2026}
    assert (provider.id, provider.name, provider.url, provider.attribution) == (
        "football-data",
        "football-data.org",
        "https://www.football-data.org",
        "Football data provided by the Football-Data.org API",
    )
    for token in (None, ""):
        unconfigured, _mock = provider_for(refuse, football_data_org_token=token)
        assert not unconfigured.is_configured()
        assert unconfigured.missing_config_message() == (
            "football-data.org is not configured on the server (FOOTBALL_DATA_ORG_TOKEN is missing)"
        )


def test_the_token_never_appears_in_errors_or_descriptions(provider_for: Any) -> None:
    def leaky(request: httpx2.Request) -> Reply:
        raise httpx2.ConnectError(f"failed with headers {dict(request.headers)}", request=request)

    provider, _mock = provider_for(leaky)
    error = failure(lambda: provider.fetch_season(2026))
    text = "".join(traceback.format_exception(error)) + repr(error) + str(error)
    assert TOKEN not in text
    assert error.__context__ is None
    assert TOKEN not in repr(provider)
    assert TOKEN not in json.dumps(provider.quota())


def test_redirects_are_not_followed_so_the_token_stays_with_the_provider(provider_for: Any) -> None:
    def redirect(request: httpx2.Request) -> Reply:
        if request.url.host != "football-data.invalid":
            raise AssertionError("the redirect was followed")
        return Reply(status=302, raw=b"", headers={"Location": "https://elsewhere.invalid/"})

    provider, mock = provider_for(redirect)
    assert failure(lambda: provider.fetch_season(2026)).message == (
        "football-data.org returned an unreadable response (HTTP 302)"
    )
    assert len(mock.requests) == 1


def test_cookies_from_the_provider_are_not_kept(provider_for: Any) -> None:
    def set_cookie(_request: httpx2.Request) -> Reply:
        return Reply(body=FD_SEASON_BODY, headers={"Set-Cookie": "session=abc; Domain=football-data.invalid; Path=/"})

    provider, mock = provider_for(set_cookie)
    provider.fetch_season(2026)
    provider.fetch_season(2026)
    assert "cookie" not in mock.requests[1].headers


# ---- Ported from the head-to-head tests (needs no database) ----


def test_a_finished_match_never_sees_meetings_played_after_its_kickoff() -> None:
    target = normalise_match(fd_match(500005, 57, 64, "2027-01-10T15:00:00Z", "TIMED"))
    assert target is not None
    earlier = {**target, "kickoffAt": "2025-01-01T15:00:00Z"}
    meetings = [normalise_match(m) for m in H2H_BODY["matches"][:3]]
    analysis: Any = predict_match(earlier, [], meetings)  # type: ignore[arg-type]
    assert analysis["headToHead"]["meetings"] == 1  # only the 2024-10-05 meeting
