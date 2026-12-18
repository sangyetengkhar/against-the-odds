"""The match endpoints against the protected test database (marker `database`).

Ports the four match tests of server/tests/api.test.js (fixtures provider, as there) and adds
what the contract scenario cannot show: an empty or stale cache with synchronisation disabled,
and several requests at once sharing one season synchronisation or one head-to-head request,
failures reaching every waiting request, and connections returned afterwards. Every provider
reply comes from a mock transport with synthetic data; nothing contacts football-data.org.
"""

import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from datetime import UTC, datetime
from typing import Any

import httpx2
import pytest
from api_support import START_MS, api_settings, load_contract_seed
from fastapi.testclient import TestClient
from football_support import FD_SEASON_BODY, H2H_BODY, MockProvider, Reply, join_all, run_in_threads, wait_for_waiters
from sqlalchemy import text

from app.db.engine import Database
from app.football.dev_fixtures import FixturesProvider
from app.football.http import create_http_client
from app.football.service import FootballService
from app.main import create_app

pytestmark = pytest.mark.database

NEXT_SEASON = datetime.now(UTC).year + 1  # every generated match is still to be played


def checked_out(database: Database) -> int:
    pool: Any = database.engine.pool
    return int(pool.checkedout())


@pytest.fixture
def empty_tables(database: Database) -> Iterator[Database]:
    with database.transaction() as connection:
        connection.execute(text("DELETE FROM predictions"))
        connection.execute(text("DELETE FROM matches"))
        connection.execute(text("DELETE FROM users"))
    yield database
    assert checked_out(database) == 0, "a request kept a connection"


def match_id(database: Database, external_id: int) -> int:
    with database.connect() as connection:
        query = text("SELECT id FROM matches WHERE external_match_id = :id AND provider = 'football-data'")
        return int(connection.execute(query, {"id": external_id}).scalar_one())


def football(client: TestClient) -> FootballService:
    service: FootballService = client.app.state.resources.football  # type: ignore[attr-defined]
    return service


# ---- Ports of the Express tests (fixtures provider) ----


@pytest.fixture
def fixtures_client(empty_tables: Database) -> Iterator[TestClient]:
    settings = api_settings(football_provider="fixtures", football_sync_enabled=True, football_season=NEXT_SEASON)
    with TestClient(create_app(settings, database=empty_tables)) as client:
        yield client


def test_matches_are_fixtures_labelled_as_development_data(fixtures_client: TestClient) -> None:
    response = fixtures_client.get("/api/matches")
    assert response.status_code == 200
    assert len(response.json()["data"]) == 380
    assert response.json()["meta"]["source"] == "fixtures"


def test_the_status_filter_returns_only_upcoming_fixtures(fixtures_client: TestClient) -> None:
    response = fixtures_client.get("/api/matches?status=upcoming")
    assert response.status_code == 200
    upcoming = response.json()["data"]
    assert upcoming
    assert all(match["status"] == "NS" for match in upcoming)


def test_one_match_404_for_unknown_and_400_for_a_bad_id(fixtures_client: TestClient) -> None:
    first = fixtures_client.get("/api/matches?status=upcoming").json()["data"][0]["id"]
    assert fixtures_client.get(f"/api/matches/{first}").json()["data"]["id"] == first
    assert fixtures_client.get("/api/matches/999999").status_code == 404
    assert fixtures_client.get("/api/matches/abc").status_code == 400


def test_an_analysis_has_probabilities_totalling_100(fixtures_client: TestClient) -> None:
    first = fixtures_client.get("/api/matches?status=upcoming").json()["data"][0]["id"]
    response = fixtures_client.get(f"/api/matches/{first}/analysis")
    assert response.status_code == 200
    probabilities = response.json()["data"]["analysis"]["probabilities"]
    assert probabilities["homeWin"] + probabilities["draw"] + probabilities["awayWin"] == 100
    assert len(response.json()["data"]["analysis"]["factors"]) == 5
    assert response.json()["meta"]["headToHeadSource"] == "fixtures"


# ---- Synchronisation disabled (the development default) ----


def test_an_empty_cache_with_sync_disabled_is_503_after_id_validation(empty_tables: Database) -> None:
    with TestClient(create_app(api_settings(), database=empty_tables, clock=lambda: START_MS)) as client:
        message = "Football data is unavailable right now. Football data synchronization is disabled on this server"
        for path in ("/api/matches", "/api/matches/1", "/api/matches/1/analysis"):
            response = client.get(path)
            assert (response.status_code, response.json()) == (503, {"error": {"message": message}})
        assert client.get("/api/matches/abc").status_code == 400  # validated before the season is loaded


def test_a_stale_cache_is_served_with_a_warning(empty_tables: Database) -> None:
    load_contract_seed(empty_tables)
    two_hours_later = START_MS + 2 * 3_600_000
    with TestClient(create_app(api_settings(), database=empty_tables, clock=lambda: two_hours_later)) as client:
        listing = client.get("/api/matches")
        analysis = client.get(f"/api/matches/{match_id(empty_tables, 700010)}/analysis")
    for response in (listing, analysis):
        assert response.status_code == 200
        meta = response.json()["meta"]
        assert meta["stale"] is True
        assert meta["warning"] == (
            "Showing the last saved data from football-data.org. "
            "Football data synchronization is disabled on this server"
        )
    assert len(listing.json()["data"]) == 13
    assert analysis.json()["meta"]["headToHeadSource"] == "season"


# ---- Several requests at once ----


def test_simultaneous_listings_share_one_season_synchronisation(
    empty_tables: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = api_settings(football_provider="fixtures", football_sync_enabled=True, football_season=NEXT_SEASON)
    release = threading.Event()
    generated: list[int] = []
    real_fetch = FixturesProvider.fetch_season

    def blocking_fetch(self: FixturesProvider, season: int, now: datetime | None = None) -> list[Any]:
        generated.append(season)
        assert release.wait(10), "the test never released the synchronisation"
        return real_fetch(self, season, now)

    monkeypatch.setattr(FixturesProvider, "fetch_season", blocking_fetch)
    with TestClient(create_app(settings, database=empty_tables)) as client:
        threads, results = run_in_threads(6, lambda: client.get("/api/matches"))
        wait_for_waiters(_season_future(client), 5)
        release.set()
        join_all(threads)

    assert generated == [NEXT_SEASON]
    for result in results:
        assert result.status_code == 200  # type: ignore[union-attr]
        assert len(result.json()["data"]) == 380  # type: ignore[union-attr]
    with empty_tables.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM matches")).scalar_one() == 380


def _season_future(client: TestClient) -> Future[Any] | None:
    return _poll(lambda: next((state.in_flight for state in football(client)._sync.values()), None))


def _h2h_future(client: TestClient) -> Future[Any] | None:
    return _poll(lambda: next(iter(football(client)._h2h_in_flight.values()), None))


def _poll[T](read: Callable[[], T | None], timeout: float = 5.0) -> T | None:
    deadline = time.monotonic() + timeout
    while (value := read()) is None and time.monotonic() < deadline:
        time.sleep(0.001)
    return value


def provider_app(database: Database, handler: Callable[[httpx2.Request], Reply]) -> tuple[Any, MockProvider]:
    mock = MockProvider(handler)
    settings = api_settings(football_sync_enabled=True)
    app = create_app(
        settings, database=database, http_client=create_http_client(httpx2.MockTransport(mock)), clock=lambda: START_MS
    )
    return app, mock


def test_simultaneous_analyses_share_one_head_to_head_request(empty_tables: Database) -> None:
    release = threading.Event()

    def handler(request: httpx2.Request) -> Reply:
        if "head2head" in request.url.path:
            assert release.wait(10), "the test never released the head-to-head request"
            return Reply(body=H2H_BODY)
        return Reply(body=FD_SEASON_BODY)

    app, mock = provider_app(empty_tables, handler)
    with TestClient(app) as client:
        assert client.get("/api/matches").status_code == 200  # the season sync, first
        target = f"/api/matches/{match_id(empty_tables, 500005)}/analysis"
        threads, results = run_in_threads(5, lambda: client.get(target))
        wait_for_waiters(_h2h_future(client), 4)
        release.set()
        join_all(threads)
        cached = client.get(target)
        assert football(client)._h2h_in_flight == {}

    assert [url.count("head2head") for url in mock.urls] == [0, 1]
    for result in results:
        assert result.status_code == 200  # type: ignore[union-attr]
        assert result.json()["meta"]["headToHeadSource"] == "live"  # type: ignore[union-attr]
    assert cached.json()["meta"]["headToHeadSource"] == "cache"
    assert results[0].json()["data"]["analysis"] == cached.json()["data"]["analysis"]  # type: ignore[union-attr]


def test_a_failed_head_to_head_reaches_every_waiter_as_the_fallback(empty_tables: Database) -> None:
    release = threading.Event()

    def handler(request: httpx2.Request) -> Reply:
        if "head2head" in request.url.path:
            assert release.wait(10)
            return Reply(status=500, body={"message": "synthetic failure"})
        return Reply(body=FD_SEASON_BODY)

    app, mock = provider_app(empty_tables, handler)
    with TestClient(app) as client:
        client.get("/api/matches")
        target = f"/api/matches/{match_id(empty_tables, 500005)}/analysis"
        threads, results = run_in_threads(4, lambda: client.get(target))
        wait_for_waiters(_h2h_future(client), 3)
        release.set()
        join_all(threads)
        assert football(client)._h2h_in_flight == {}
        # Nothing was cached, so the next analysis asks again (and fails again).
        assert client.get(target).json()["meta"]["headToHeadSource"] == "unavailable"

    assert [result.status_code for result in results] == [200] * 4  # type: ignore[union-attr]
    # 500005 (57 v 64) has no finished meeting in the synthetic season: nothing to fall back on.
    assert {result.json()["meta"]["headToHeadSource"] for result in results} == {"unavailable"}  # type: ignore[union-attr]
    assert sum("head2head" in url for url in mock.urls) == 2


def test_a_failed_season_synchronisation_reaches_every_request(empty_tables: Database) -> None:
    release = threading.Event()

    def handler(_request: httpx2.Request) -> Reply:
        assert release.wait(10)
        return Reply(status=500, body={"message": "synthetic failure"})

    app, mock = provider_app(empty_tables, handler)
    with TestClient(app) as client:
        threads, results = run_in_threads(4, lambda: client.get("/api/matches"))
        wait_for_waiters(_season_future(client), 3)
        release.set()
        join_all(threads)
        again = client.get("/api/matches")  # within the cooldown: no new request

    assert len(mock.urls) == 1
    for response in [*results, again]:
        assert response.status_code == 503  # type: ignore[union-attr]
        message = response.json()["error"]["message"]  # type: ignore[union-attr]
        assert message.startswith("Football data is unavailable right now. football-data.org")
        assert "synthetic failure" not in message
