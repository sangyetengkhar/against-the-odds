"""The football service against the real test database: ports of the Express football tests
(sync, caching and errors; head-to-head; provider isolation) and the database guarantees of
the Python service (atomic writes, no writes with sync disabled, isolation, pool cleanup).

These use the shared protected lifecycle (the `database` fixture). Each test starts from empty
tables (deleted only in against_the_odds_test) and builds its own synthetic data. The provider
answers through httpx2.MockTransport with fictional clubs; settings are synthetic, with
synchronization enabled only for these services. The real clock is used, because the cache age
comes from PostgreSQL's NOW().
"""

import json
import threading
from collections.abc import Callable, Iterator
from typing import Any

import httpx2
import pytest
from football_support import (
    FD_SEASON_BODY,
    FORBIDDEN,
    H2H_BODY,
    TOKEN,
    MockProvider,
    Reply,
    fd_match,
    football_settings,
    join_all,
    refuse,
    run_in_threads,
    wait_for_waiters,
)
from sqlalchemy import text

from app.db.engine import Database
from app.errors import AppError
from app.football.football_data_org import normalise_match
from app.football.http import create_http_client
from app.football.service import SYNC_DISABLED_MESSAGE, DatabaseMatchRepository, FootballService
from app.matches import repository as matches
from app.prediction.engine import predict_match

pytestmark = pytest.mark.database

SCOPE_KEY = "football-data:2021:2026"

# A synthetic row in the shape the omitted API-Football adapter stored (provider "api-football").
API_FOOTBALL_ROW: dict[str, object] = {
    "provider": "api-football",
    "externalMatchId": 123456,
    "leagueId": 39,
    "season": 2026,
    "competition": "Premier League",
    "competitionLogo": "https://media.api-sports.io/football/leagues/39.png",
    "round": "Regular Season - 1",
    "venue": "Test Stadium",
    "homeTeamId": 33,
    "homeTeam": "Club 33",
    "homeTeamLogo": "https://media.api-sports.io/football/teams/33.png",
    "awayTeamId": 34,
    "awayTeam": "Club 34",
    "awayTeamLogo": "https://media.api-sports.io/football/teams/34.png",
    "kickoffAt": "2026-09-01T15:00:00+00:00",
    "status": "NS",
    "homeScore": None,
    "awayScore": None,
}


def checked_out(database: Database) -> int:
    pool: Any = database.engine.pool
    return int(pool.checkedout())


@pytest.fixture(autouse=True)
def empty_tables(database: Database) -> Iterator[None]:
    with database.transaction() as connection:
        connection.execute(text("DELETE FROM predictions"))
        connection.execute(text("DELETE FROM matches"))
        connection.execute(text("DELETE FROM users"))
    yield
    assert checked_out(database) == 0, "the service kept a database connection"


type ServiceFactory = Callable[..., tuple[FootballService, MockProvider]]


@pytest.fixture
def make_service(database: Database) -> Iterator[ServiceFactory]:
    clients: list[httpx2.Client] = []

    def make(
        handler: Any = None, *, wait_timeout_seconds: float = 30.0, **settings: Any
    ) -> tuple[FootballService, MockProvider]:
        mock = MockProvider(handler)
        clients.append(create_http_client(httpx2.MockTransport(mock)))
        service = FootballService(
            football_settings(**settings),
            DatabaseMatchRepository(database),
            client=clients[-1],
            wait_timeout_seconds=wait_timeout_seconds,
        )
        return service, mock

    yield make
    for client in clients:
        client.close()


def make_stale(database: Database) -> None:
    with database.transaction() as connection:
        connection.execute(text("UPDATE matches SET updated_at = NOW() - INTERVAL '2 hours'"))


def match_count(database: Database) -> int:
    with database.connect() as connection:
        return int(connection.execute(text("SELECT COUNT(*) FROM matches")).scalar_one())


def write_snapshot(database: Database) -> str:
    """Every row's physical location and inserting transaction: any write (even an update to the
    same values) changes it."""
    with database.connect() as connection:
        return str(
            connection.execute(
                text("SELECT COALESCE(string_agg(ctid::text || ':' || xmin::text, ',' ORDER BY id), '') FROM matches")
            ).scalar_one()
        )


def app_error(call: Callable[[], object]) -> AppError:
    with pytest.raises(AppError) as raised:
        call()
    return raised.value


def seed(make_service: ServiceFactory) -> list[Any]:
    service, _mock = make_service(lambda _r: Reply(body=FD_SEASON_BODY))
    season: list[Any] = service.get_season_matches()["matches"]
    return season


# ---- Ported: football-data.org sync, caching and errors ----


def test_a_first_request_fetches_the_season_with_the_token_and_stores_it_under_the_provider(
    make_service: ServiceFactory,
) -> None:
    def handler(_request: httpx2.Request) -> Reply:
        return Reply(body=FD_SEASON_BODY, headers={"x-requests-available-minute": "9", "x-requestcounter-reset": "60"})

    service, mock = make_service(handler)
    result = service.get_season_matches()
    assert mock.requests[0].headers["X-Auth-Token"] == TOKEN
    assert mock.urls[0].endswith("/competitions/PL/matches?season=2026")
    meta = result["meta"]
    assert meta["source"] == "live"
    assert meta["provider"]["id"] == "football-data"
    assert meta["provider"]["attribution"] == "Football data provided by the Football-Data.org API"
    assert len(result["matches"]) == 6
    assert all(
        m["provider"] == "football-data" and m["leagueId"] == 2021 and m["season"] == 2026 for m in result["matches"]
    )
    status = service.get_provider_status()
    assert status["rateLimit"]["providerRemainingThisMinute"] == 9
    assert TOKEN not in json.dumps(status, default=str)


def test_a_second_request_within_the_ttl_is_served_from_the_database(make_service: ServiceFactory) -> None:
    seed(make_service)
    service, mock = make_service(refuse)
    assert service.get_season_matches()["meta"]["source"] == "cache"
    assert mock.requests == []


def test_concurrent_requests_with_a_stale_cache_share_one_provider_call(
    make_service: ServiceFactory, database: Database
) -> None:
    seed(make_service)
    make_stale(database)
    entered, release = threading.Event(), threading.Event()

    def held(_request: httpx2.Request) -> Reply:
        entered.set()
        assert release.wait(10)
        return Reply(body=FD_SEASON_BODY)

    service, mock = make_service(held)
    threads, results = run_in_threads(4, service.get_season_matches)
    assert entered.wait(5)
    wait_for_waiters(service._sync[SCOPE_KEY].in_flight, 3)
    release.set()
    join_all(threads)
    assert len(mock.requests) == 1
    assert all(not isinstance(r, BaseException) and len(r["matches"]) == 6 for r in results)
    assert service._sync[SCOPE_KEY].in_flight is None


def test_http_403_with_a_cached_copy_serves_it_marked_stale_and_backs_off(
    make_service: ServiceFactory, database: Database
) -> None:
    seed(make_service)
    make_stale(database)
    service, mock = make_service(lambda _r: Reply(status=403, body=FORBIDDEN))
    result = service.get_season_matches()
    assert len(result["matches"]) == 6
    assert result["meta"]["source"] == "cache"
    assert result["meta"]["stale"] is True
    assert (
        "football-data.org refused access: The resource you are looking for is restricted" in result["meta"]["warning"]
    )

    mock.handler = refuse  # during the back-off period the provider is not called again
    assert service.get_season_matches()["meta"]["stale"] is True
    assert len(mock.requests) == 1


def test_http_403_with_an_empty_cache_is_a_503(make_service: ServiceFactory) -> None:
    service, _mock = make_service(lambda _r: Reply(status=403, body={"message": "Restricted", "errorCode": 403}))
    error = app_error(service.get_season_matches)
    assert error.status_code == 503
    assert "refused access" in error.message


def test_http_429_is_a_429_and_blocks_further_calls_until_the_reset(make_service: ServiceFactory) -> None:
    service, mock = make_service(
        lambda _r: Reply(
            status=429, body={"message": "You reached your request limit."}, headers={"x-requestcounter-reset": "42"}
        )
    )
    assert app_error(service.get_season_matches).status_code == 429
    assert len(mock.requests) == 1
    assert service.get_provider_status()["rateLimit"]["blockedForSeconds"] > 40


def test_a_network_failure_with_an_empty_cache_is_a_503(make_service: ServiceFactory) -> None:
    def unreachable(_request: httpx2.Request) -> Reply:
        raise httpx2.ConnectError("fetch failed")

    service, _mock = make_service(unreachable)
    error = app_error(service.get_season_matches)
    assert error.status_code == 503
    assert "could not be reached" in error.message


def test_an_unreadable_response_is_a_503(make_service: ServiceFactory) -> None:
    service, _mock = make_service(lambda _r: httpx2.Response(502, content=b"<html>Bad gateway</html>"))
    assert app_error(service.get_season_matches).status_code == 503


def test_the_local_throttle_refuses_requests_beyond_the_limit_without_calling_the_provider(
    make_service: ServiceFactory, database: Database
) -> None:
    service, mock = make_service(lambda _r: Reply(body=FD_SEASON_BODY), football_data_org_requests_per_minute=1)
    assert service.get_season_matches()["meta"]["source"] == "live"  # uses the only request this minute
    make_stale(database)
    second = service.get_season_matches()
    assert second["meta"]["stale"] is True
    assert "request limit reached (1 per minute)" in second["meta"]["warning"]
    assert len(mock.requests) == 1


def test_a_response_for_a_different_season_is_rejected_and_nothing_is_stored(
    make_service: ServiceFactory, database: Database
) -> None:
    old = [{**m, "season": {"startDate": "2025-08-15"}} for m in FD_SEASON_BODY["matches"]]
    service, _mock = make_service(lambda _r: Reply(body={**FD_SEASON_BODY, "matches": old}))
    error = app_error(service.get_season_matches)
    assert "returned season 2025 when 2026 was requested" in error.message
    assert match_count(database) == 0


def test_a_missing_token_gives_a_clear_503_and_never_calls_the_provider(make_service: ServiceFactory) -> None:
    service, _mock = make_service(refuse, football_data_org_token="")
    error = app_error(service.get_season_matches)
    assert error.status_code == 503
    assert "FOOTBALL_DATA_ORG_TOKEN is missing" in error.message
    assert service.get_provider_info()["configured"] is False


# ---- Ported: head-to-head ----


def target_of(season: list[Any], external_id: int) -> Any:
    return next(m for m in season if m["externalMatchId"] == external_id)


def test_meetings_are_counted_from_the_individual_match_records(make_service: ServiceFactory) -> None:
    season = seed(make_service)
    target = target_of(season, 500005)  # Club 57 v Club 64, upcoming
    service, mock = make_service(lambda _r: Reply(body=H2H_BODY))
    h2h = service.get_head_to_head(target, season)
    assert h2h["source"] == "live"
    assert mock.urls[0].endswith("/matches/500005/head2head?limit=20")
    assert len(h2h["matches"]) == 3
    analysis: Any = predict_match(target, season, h2h["matches"])
    assert analysis["headToHead"]["meetings"] == 2  # only finished meetings before kickoff
    assert analysis["headToHead"]["homeWins"] == 1
    assert analysis["headToHead"]["draws"] == 1


def test_repeat_lookups_come_from_the_cache_and_concurrent_lookups_share_one_request(
    make_service: ServiceFactory,
) -> None:
    season = seed(make_service)
    target = target_of(season, 500005)
    service, mock = make_service(lambda _r: Reply(body=H2H_BODY))
    service.get_head_to_head(target, season)
    mock.handler = refuse
    assert service.get_head_to_head(target, season)["source"] == "cache"

    entered, release = threading.Event(), threading.Event()

    def held(_request: httpx2.Request) -> Reply:
        entered.set()
        assert release.wait(10)
        return Reply(body=H2H_BODY)

    fresh, fresh_mock = make_service(held)  # a new service: an empty head-to-head cache
    threads, results = run_in_threads(3, lambda: fresh.get_head_to_head(target, season))
    assert entered.wait(5)
    wait_for_waiters(next(iter(fresh._h2h_in_flight.values())), 2)
    release.set()
    join_all(threads)
    assert len(fresh_mock.requests) == 1
    assert all(not isinstance(r, BaseException) and r["source"] == "live" for r in results)


def test_a_failed_head_to_head_falls_back_to_same_season_meetings_then_to_unavailable(
    make_service: ServiceFactory,
) -> None:
    season = seed(make_service)
    service, _mock = make_service(lambda _r: Reply(status=403, body={"message": "Restricted", "errorCode": 403}))
    with_season = service.get_head_to_head(target_of(season, 500005), season)  # 57 v 64 have not met yet
    assert with_season == {"matches": None, "source": "unavailable"}

    played = target_of(season, 500003)  # 61 v 64
    rematch = {**played, "id": -1, "externalMatchId": 777, "kickoffAt": "2027-02-01T15:00:00Z", "status": "NS"}
    rematch.update(homeScore=None, awayScore=None)
    fallback = service.get_head_to_head(rematch, season)
    assert fallback["source"] == "season"
    assert len(fallback["matches"]) == 1


def test_head_to_head_requests_keep_two_requests_per_minute_for_the_season_sync(make_service: ServiceFactory) -> None:
    season = seed(make_service)
    service, mock = make_service(lambda _r: Reply(body={"matches": []}), football_data_org_requests_per_minute=3)
    other = target_of(season, 500006)
    service.get_head_to_head(other, season)  # the 1st request is allowed
    second = service.get_head_to_head({**other, "homeTeamId": 999, "externalMatchId": 888}, season)
    assert len(mock.requests) == 1  # the 2nd is refused locally, leaving 2 for the sync
    assert second["source"] == "unavailable"


# ---- Ported: provider isolation in the database ----


def football_data_row(external_id: int, **changes: object) -> dict[str, object]:
    row = normalise_match(fd_match(external_id, 57, 61, "2026-09-01T15:00:00Z", "TIMED"))
    assert row is not None
    return {**row, **changes}


def test_the_same_external_id_from_two_providers_is_stored_as_two_matches(database: Database) -> None:
    base = football_data_row(123456)
    matches.upsert_matches(database, [base, API_FOOTBALL_ROW])
    matches.upsert_matches(database, [{**base, "status": "FT", "homeScore": 1, "awayScore": 0}])
    with database.connect() as connection:
        rows = connection.execute(
            text("SELECT provider, status FROM matches WHERE external_match_id = 123456 ORDER BY provider")
        ).all()
    assert [tuple(row) for row in rows] == [("api-football", "NS"), ("football-data", "FT")]


def test_season_queries_return_only_the_requested_provider_competition_and_season(database: Database) -> None:
    matches.upsert_matches(database, [football_data_row(1), football_data_row(2), API_FOOTBALL_ROW])
    football_data = matches.find_matches_by_season(database, "football-data", 2021, 2026)
    api_football = matches.find_matches_by_season(database, "api-football", 39, 2026)
    assert len(football_data) == 2
    assert all(m["provider"] == "football-data" for m in football_data)
    assert [m["provider"] for m in api_football] == ["api-football"]
    assert matches.find_matches_by_season(database, "football-data", 2021, 2025) == []


def test_switching_to_fixtures_never_shows_fictional_data_under_the_real_provider(make_service: ServiceFactory) -> None:
    seed(make_service)
    fixtures, _mock = make_service(refuse, football_provider="fixtures")
    dev = fixtures.get_season_matches()
    assert dev["meta"]["source"] == "fixtures"
    assert all(m["provider"] == "fixtures" and m["leagueId"] == 9999 for m in dev["matches"])

    real, _mock = make_service(refuse)  # the football-data cache is fresh
    assert all(m["provider"] == "football-data" for m in real.get_season_matches()["matches"])


# ---- Database guarantees of the Python service ----


def test_disabled_sync_never_writes_and_never_calls_the_provider(
    make_service: ServiceFactory, database: Database
) -> None:
    seed(make_service)
    matches.upsert_matches(database, [API_FOOTBALL_ROW])
    before = write_snapshot(database)

    disabled, mock = make_service(refuse, football_sync_enabled=False)
    assert disabled.get_season_matches()["meta"]["source"] == "cache"  # fresh

    make_stale(database)
    before = write_snapshot(database)
    stale = disabled.get_season_matches()["meta"]
    assert stale["stale"] is True
    assert stale["warning"].endswith(SYNC_DISABLED_MESSAGE)
    season = disabled.get_season_matches()["matches"]
    assert disabled.get_head_to_head(target_of(season, 500005), season)["source"] == "unavailable"

    fixtures, fixtures_mock = make_service(refuse, football_provider="fixtures", football_sync_enabled=False)
    assert app_error(fixtures.get_season_matches).message.endswith(SYNC_DISABLED_MESSAGE)  # empty, not generated

    assert write_snapshot(database) == before
    assert mock.requests == []
    assert fixtures_mock.requests == []
    assert disabled.get_provider_status()["lastError"] is None


def test_a_batch_with_an_invalid_match_is_rolled_back_and_reported_safely(
    make_service: ServiceFactory, database: Database, caplog: Any
) -> None:
    seed(make_service)
    make_stale(database)
    before = write_snapshot(database)
    broken = [*FD_SEASON_BODY["matches"][:3], {**FD_SEASON_BODY["matches"][3], "utcDate": None}]
    service, _mock = make_service(lambda _r: Reply(body={**FD_SEASON_BODY, "matches": broken}))
    meta = service.get_season_matches()["meta"]
    assert meta["stale"] is True
    assert meta["warning"].endswith(
        'null value in column "kickoff_at" of relation "matches" violates not-null constraint'
    )
    assert write_snapshot(database) == before  # the three valid matches before it were rolled back too
    assert "Failing row" not in caplog.text + meta["warning"]  # PostgreSQL's DETAIL repeats the row
    assert all(record.exc_info is None for record in caplog.records)


def test_a_sync_leaves_other_providers_rows_untouched(make_service: ServiceFactory, database: Database) -> None:
    matches.upsert_matches(database, [API_FOOTBALL_ROW])
    with database.connect() as connection:
        before = connection.execute(
            text("SELECT ctid::text, xmin::text FROM matches WHERE provider = 'api-football'")
        ).one()
    seed(make_service)
    with database.connect() as connection:
        after = connection.execute(
            text("SELECT ctid::text, xmin::text FROM matches WHERE provider = 'api-football'")
        ).one()
    assert tuple(after) == tuple(before)
    assert match_count(database) == 7


def test_no_database_connection_is_held_while_the_provider_is_called(
    make_service: ServiceFactory, database: Database
) -> None:
    held_during_request: list[int] = []

    def record(_request: httpx2.Request) -> Reply:
        held_during_request.append(checked_out(database))
        return Reply(body=FD_SEASON_BODY)

    service, _mock = make_service(record)
    service.get_season_matches()
    assert held_during_request == [0]


def test_a_failed_sync_returns_every_connection(make_service: ServiceFactory, database: Database) -> None:
    service, _mock = make_service(lambda _r: Reply(status=500, body={}))
    app_error(service.get_season_matches)
    assert checked_out(database) == 0
    assert service._sync[SCOPE_KEY].in_flight is None
