"""The football service without a database: caching, cooldown, disabled sync, head-to-head,
failure handling and thread safety.

An in-memory repository stands in for PostgreSQL (the database tests cover the real one), the
clock is injected, and the provider answers through httpx2.MockTransport. Concurrency tests use
real threads; they wait for events and for the number of threads blocked on a request (see
wait_for_waiters), never for a fixed time.
"""

import logging
import threading
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx2
import pytest
from football_support import (
    FD_SEASON_BODY,
    FORBIDDEN,
    H2H_BODY,
    TOKEN,
    FakeClock,
    InMemoryMatchRepository,
    MockProvider,
    Reply,
    build_service,
    football_settings,
    join_all,
    refuse,
    run_in_threads,
    wait_for_waiters,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.errors import AppError
from app.football.providers import FootballProvider
from app.football.rate_limiter import RateLimitSnapshot
from app.football.service import (
    FAILURE_BACKOFF_MS,
    H2H_TTL_MS,
    SYNC_DISABLED_MESSAGE,
    FootballService,
    safe_message,
)
from app.js_compat import to_iso_string

SCOPE_KEY = "football-data:2021:2026"
STALE_WARNING = "Showing the last saved data from football-data.org. "


class Harness:
    """A service with an in-memory repository, a fake clock and a mocked provider."""

    def __init__(self, handler: Any = None, *, wait_timeout_seconds: float = 30.0, **settings: Any) -> None:
        self.clock = FakeClock()
        self.repository = InMemoryMatchRepository(self.clock)
        self.mock = MockProvider(handler)
        self.service, self.client = build_service(
            self.repository,
            self.mock,
            clock=self.clock,
            settings=football_settings(**settings),
            wait_timeout_seconds=wait_timeout_seconds,
        )

    def seed(self) -> list[Any]:
        """Stores the synthetic season as if synced now; returns the stored matches."""
        handler = self.mock.handler
        self.mock.handler = lambda _r: Reply(body=FD_SEASON_BODY)
        try:
            matches: list[Any] = self.service.get_season_matches()["matches"]
        finally:
            self.mock.handler = handler
            self.mock.requests.clear()
        return matches

    def close(self) -> None:
        self.client.close()


@pytest.fixture
def harnesses() -> Iterator[list[Harness]]:
    created: list[Harness] = []
    yield created
    for harness in created:
        harness.close()


@pytest.fixture
def make(harnesses: list[Harness]) -> Any:
    def build(handler: Any = None, **options: Any) -> Harness:
        harnesses.append(Harness(handler, **options))
        return harnesses[-1]

    return build


def app_error(call: Any) -> AppError:
    with pytest.raises(AppError) as raised:
        call()
    return raised.value


def in_flight(service: FootballService) -> Any:
    return service._sync[SCOPE_KEY].in_flight


# ---- Freshness and sync ----


def test_a_first_request_syncs_and_reports_a_live_source(make: Any) -> None:
    harness = make(lambda _r: Reply(body=FD_SEASON_BODY))
    result = harness.service.get_season_matches()
    assert len(result["matches"]) == 6
    assert result["meta"] == {
        "source": "live",
        "provider": {
            "id": "football-data",
            "name": "football-data.org",
            "url": "https://www.football-data.org",
            "attribution": "Football data provided by the Football-Data.org API",
        },
        "lastSyncedAt": to_iso_string(datetime.fromtimestamp(harness.clock() / 1000, UTC)),
        "season": 2026,
    }
    assert list(result["meta"]) == ["source", "provider", "lastSyncedAt", "season"]
    assert isinstance(result["meta"]["lastSyncedAt"], str)  # new Date().toISOString(), as in Express
    assert harness.repository.upserts == 1


def test_the_cache_is_fresh_for_exactly_the_ttl(make: Any) -> None:
    harness = make(refuse)
    harness.seed()
    harness.clock.advance(60 * 60_000 - 1)
    meta = harness.service.get_season_matches()["meta"]
    assert meta["source"] == "cache"
    assert isinstance(meta["lastSyncedAt"], datetime)  # the database's value
    assert "stale" not in meta
    harness.clock.advance(1)  # now exactly 60 minutes old: stale
    harness.mock.handler = lambda _r: Reply(body=FD_SEASON_BODY)
    assert harness.service.get_season_matches()["meta"]["source"] == "live"
    assert len(harness.mock.requests) == 1


def test_a_configured_ttl_is_used(make: Any) -> None:
    harness = make(refuse, football_cache_ttl_minutes=5)
    harness.seed()
    harness.clock.advance(5 * 60_000)
    harness.mock.handler = lambda _r: Reply(body=FD_SEASON_BODY)
    assert harness.service.get_season_matches()["meta"]["source"] == "live"


def test_a_provider_failure_with_a_cached_copy_serves_it_marked_stale(make: Any) -> None:
    harness = make()
    harness.seed()
    harness.repository.make_stale()
    harness.mock.handler = lambda _r: Reply(status=403, body=FORBIDDEN)
    result = harness.service.get_season_matches()
    assert len(result["matches"]) == 6
    meta = result["meta"]
    assert list(meta) == ["source", "provider", "lastSyncedAt", "season", "stale", "warning"]
    assert meta["source"] == "cache"
    assert meta["stale"] is True
    assert meta["warning"] == (
        STALE_WARNING + "football-data.org refused access: The resource you are looking for is restricted."
    )
    assert harness.service.get_provider_status()["lastError"] == (
        "football-data.org refused access: The resource you are looking for is restricted."
    )


def test_an_empty_cache_with_a_failure_is_unavailable(make: Any) -> None:
    harness = make(lambda _r: Reply(status=403, body={"message": "Restricted"}))
    error = app_error(harness.service.get_season_matches)
    assert (error.status_code, error.message) == (
        503,
        "Football data is unavailable right now. football-data.org refused access: Restricted",
    )


def test_an_empty_cache_with_a_rate_limit_is_a_429(make: Any) -> None:
    harness = make(lambda _r: Reply(status=429, body={}, headers={"x-requestcounter-reset": "42"}))
    error = app_error(harness.service.get_season_matches)
    assert error.status_code == 429
    assert error.message == (
        "Football data is unavailable right now. football-data.org rate limit reached. Please try again in a minute"
    )
    assert error.retry_after_seconds is None  # Express's wrapper carries no retry-after either


def test_an_empty_season_without_a_failure_has_no_fixtures(make: Any) -> None:
    harness = make(lambda _r: Reply(body={**FD_SEASON_BODY, "matches": []}))
    error = app_error(harness.service.get_season_matches)
    assert (error.status_code, error.message) == (503, "No fixtures were found for season 2026.")


def test_a_missing_token_never_calls_the_provider_and_is_not_a_failure(make: Any) -> None:
    harness = make(refuse, football_data_org_token=None)
    error = app_error(harness.service.get_season_matches)
    assert (error.status_code, error.message) == (
        503,
        "Football data is unavailable right now. "
        "football-data.org is not configured on the server (FOOTBALL_DATA_ORG_TOKEN is missing)",
    )
    assert harness.service.get_provider_info()["configured"] is False
    assert harness.service.get_provider_status()["lastError"] is None


# ---- Cooldown and retry ----


def test_after_a_failure_the_provider_is_not_called_for_five_minutes(make: Any) -> None:
    harness = make()
    harness.seed()
    harness.repository.make_stale()
    harness.mock.handler = lambda _r: Reply(status=500, body={})
    harness.service.get_season_matches()
    assert len(harness.mock.requests) == 1

    harness.mock.handler = refuse
    harness.clock.advance(FAILURE_BACKOFF_MS - 1)
    again = harness.service.get_season_matches()["meta"]
    assert again["warning"] == STALE_WARNING + "football-data.org returned HTTP 500"

    harness.clock.advance(1)
    harness.mock.handler = lambda _r: Reply(body=FD_SEASON_BODY)
    assert harness.service.get_season_matches()["meta"]["source"] == "live"
    assert harness.service.get_provider_status()["lastError"] is None  # a success clears the failure


def test_a_rate_limit_shortens_the_cooldown_to_its_retry_after(make: Any) -> None:
    harness = make(football_data_org_requests_per_minute=1)
    harness.seed()  # uses the only request this minute
    harness.repository.make_stale()
    harness.mock.handler = refuse
    meta = harness.service.get_season_matches()["meta"]
    assert meta["warning"] == (
        STALE_WARNING + "football-data.org request limit reached (1 per minute). Try again in about 60 seconds"
    )
    state = harness.service._sync[SCOPE_KEY]
    assert state.retry_after_ms == 60_000

    harness.clock.advance(59_999)
    harness.service.get_season_matches()
    harness.clock.advance(1)
    harness.mock.handler = lambda _r: Reply(body=FD_SEASON_BODY)
    assert harness.service.get_season_matches()["meta"]["source"] == "live"


def test_a_long_retry_after_is_capped_at_five_minutes(make: Any) -> None:
    class SlowLimit:
        id = "football-data"
        name = "football-data.org"
        url = None
        attribution = "synthetic"
        fetch_head_to_head = None

        def is_configured(self) -> bool:
            return True

        def missing_config_message(self) -> str:
            return ""

        def active_competition(self, season: int) -> Mapping[str, Any]:
            return {"leagueId": 2021, "code": "PL", "season": season}

        def fetch_season(self, season: int) -> Sequence[Mapping[str, Any]]:
            raise AppError(429, "slow down", retry_after_seconds=3600)

        def quota(self) -> RateLimitSnapshot | None:
            return None

    clock = FakeClock()
    provider: FootballProvider = SlowLimit()
    service = FootballService(
        football_settings(), InMemoryMatchRepository(clock), providers={"football-data": provider}, clock=clock
    )
    app_error(service.get_season_matches)
    assert service._sync[SCOPE_KEY].retry_after_ms == FAILURE_BACKOFF_MS


# ---- Disabled synchronization ----


def test_disabled_sync_serves_a_fresh_cache_normally(make: Any) -> None:
    harness = make()
    harness.seed()
    harness.service._settings = football_settings(football_sync_enabled=False)
    harness.mock.handler = refuse
    meta = harness.service.get_season_matches()["meta"]
    assert meta["source"] == "cache"
    assert "stale" not in meta


def test_disabled_sync_serves_a_stale_cache_with_a_warning_and_no_request(make: Any) -> None:
    harness = make()
    harness.seed()
    harness.repository.make_stale()
    harness.service._settings = football_settings(football_sync_enabled=False)
    harness.mock.handler = refuse
    upserts = harness.repository.upserts
    meta = harness.service.get_season_matches()["meta"]
    assert meta["stale"] is True
    assert meta["warning"] == STALE_WARNING + SYNC_DISABLED_MESSAGE
    assert harness.repository.upserts == upserts
    assert harness.mock.requests == []
    status = harness.service.get_provider_status()
    assert status["lastError"] is None  # not a provider failure
    assert status["rateLimit"]["usedThisMinute"] == 1  # only the seeding sync
    assert list(status) == [
        "id",
        "name",
        "url",
        "attribution",
        "competition",
        "leagueId",
        "season",
        "configured",
        "cacheTtlMinutes",
        "rateLimit",
        "lastError",
    ]  # no new field


def test_disabled_sync_with_an_empty_cache_is_unavailable(make: Any) -> None:
    harness = make(refuse, football_sync_enabled=False)
    error = app_error(harness.service.get_season_matches)
    assert (error.status_code, error.message) == (
        503,
        "Football data is unavailable right now. Football data synchronization is disabled on this server",
    )
    assert harness.repository.upserts == 0
    assert harness.service._sync == {}  # no cooldown or failure was recorded


def test_disabled_sync_never_writes_fixtures_either(make: Any) -> None:
    harness = make(refuse, football_provider="fixtures", football_sync_enabled=False)
    error = app_error(harness.service.get_season_matches)
    assert error.message.endswith(SYNC_DISABLED_MESSAGE)
    assert harness.repository.upserts == 0


def test_disabled_sync_takes_head_to_head_from_the_fallback_without_a_request(make: Any) -> None:
    harness = make()
    season = harness.seed()
    harness.service._settings = football_settings(football_sync_enabled=False)
    harness.mock.handler = refuse
    target = next(m for m in season if m["externalMatchId"] == 500005)
    assert harness.service.get_head_to_head(target, season) == {"matches": None, "source": "unavailable"}
    played = next(m for m in season if m["externalMatchId"] == 500003)
    rematch = {**played, "id": -1, "homeScore": None, "awayScore": None}
    assert harness.service.get_head_to_head(rematch, season)["source"] == "season"
    assert harness.mock.requests == []


def test_the_fixtures_provider_syncs_only_when_enabled(make: Any) -> None:
    harness = make(refuse, football_provider="fixtures")
    result = harness.service.get_season_matches()
    assert result["meta"]["source"] == "fixtures"
    assert len(result["matches"]) == 380
    assert all(m["provider"] == "fixtures" and m["leagueId"] == 9999 for m in result["matches"])
    assert harness.service.get_provider_status()["rateLimit"] is None
    target = result["matches"][0]
    assert harness.service.get_head_to_head(target, result["matches"]) == {
        "matches": result["matches"],
        "source": "fixtures",
    }


# ---- Head-to-head ----


def test_head_to_head_is_fetched_once_and_cached_for_12_hours(make: Any) -> None:
    harness = make()
    season = harness.seed()
    target = next(m for m in season if m["externalMatchId"] == 500005)
    harness.mock.handler = lambda _r: Reply(body=H2H_BODY)
    live = harness.service.get_head_to_head(target, season)
    assert live["source"] == "live"
    assert [m["externalMatchId"] for m in live["matches"]] == [400001, 400002, 500005]  # other pairing removed

    harness.mock.handler = refuse
    harness.clock.advance(H2H_TTL_MS - 1)
    reversed_pair = {**target, "homeTeamId": target["awayTeamId"], "awayTeamId": target["homeTeamId"]}
    assert harness.service.get_head_to_head(reversed_pair, season)["source"] == "cache"  # same sorted pair

    harness.clock.advance(1)
    harness.mock.handler = lambda _r: Reply(status=403, body=FORBIDDEN)
    expired = harness.service.get_head_to_head(target, season)
    assert expired == {"matches": live["matches"], "source": "cache"}  # an expired copy beats nothing
    assert len(harness.mock.requests) == 2


def test_head_to_head_falls_back_to_the_season_then_to_unavailable(make: Any, caplog: Any) -> None:
    harness = make()
    season = harness.seed()
    harness.mock.handler = lambda _r: Reply(status=403, body={"message": "Restricted"})
    target = next(m for m in season if m["externalMatchId"] == 500005)
    with caplog.at_level(logging.WARNING, logger="app.football.service"):
        assert harness.service.get_head_to_head(target, season) == {"matches": None, "source": "unavailable"}
    assert caplog.messages == [
        "[football] football-data.org head-to-head unavailable: football-data.org refused access: Restricted"
    ]
    played = next(m for m in season if m["externalMatchId"] == 500003)
    rematch = {**played, "id": -1, "externalMatchId": 777, "homeScore": None, "awayScore": None}
    fallback = harness.service.get_head_to_head(rematch, season)
    assert fallback["source"] == "season"
    assert [m["externalMatchId"] for m in fallback["matches"]] == [500003]
    assert harness.service._h2h_in_flight == {}


def test_head_to_head_without_a_token_uses_the_fallback(make: Any) -> None:
    harness = make()
    season = harness.seed()
    harness.service._settings = football_settings(football_data_org_token=None)
    harness.service._provider._token = None
    harness.mock.handler = refuse
    target = next(m for m in season if m["externalMatchId"] == 500005)
    assert harness.service.get_head_to_head(target, season)["source"] == "unavailable"


def test_the_head_to_head_reserve_keeps_requests_for_the_sync(make: Any) -> None:
    harness = make(football_data_org_requests_per_minute=3)
    season = harness.seed()  # 1 of 3 used
    harness.mock.handler = lambda _r: Reply(body={"matches": []})
    other = next(m for m in season if m["externalMatchId"] == 500006)
    assert harness.service.get_head_to_head(other, season)["source"] == "unavailable"  # refused locally
    assert harness.mock.requests == []


# ---- Sensitive information in failures and logs ----


class FakeDiag:
    message_primary = 'null value in column "kickoff_at" of relation "matches" violates not-null constraint'


class FakePsycopgError(Exception):
    diag = FakeDiag()
    sqlstate = "23502"


def test_database_failures_are_reported_without_postgresqls_detail(make: Any, caplog: Any) -> None:
    failing_row_detail = "Failing row contains (secret-hash-value, someone@example.invalid)"
    orig = FakePsycopgError(f"{FakeDiag.message_primary}\nDETAIL:  {failing_row_detail}")
    harness = make(lambda _r: Reply(body=FD_SEASON_BODY))
    harness.repository.fail_upsert = IntegrityError("INSERT ...", {"token": TOKEN}, orig)
    with caplog.at_level(logging.WARNING, logger="app.football.service"):
        error = app_error(harness.service.get_season_matches)
    assert error.message == f"Football data is unavailable right now. {FakeDiag.message_primary}"
    assert caplog.messages == [f"[football] football-data.org sync failed: {FakeDiag.message_primary}"]
    for record in caplog.records:
        assert record.exc_info is None
        assert record.exc_text is None
    everything = caplog.text + error.message + repr(harness.service.get_provider_status())
    assert "Failing row" not in everything
    assert TOKEN not in everything
    assert error.__context__ is None


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (AppError(503, "safe"), "safe"),
        (IntegrityError("stmt", {}, FakePsycopgError("raw DETAIL")), FakeDiag.message_primary),
        (IntegrityError("stmt", {}, Exception("raw DETAIL")), "The database refused the request"),
        (PoolTimeoutError("QueuePool limit of size 2 overflow 2 reached"), "The database is not available right now"),
        (RuntimeError(f"contains {TOKEN}"), "Unexpected RuntimeError"),
    ],
)
def test_safe_messages_never_include_raw_exception_text(error: Exception, message: str) -> None:
    assert safe_message(error) == message


def test_a_full_connection_pool_fails_the_sync_predictably(make: Any) -> None:
    harness = make()
    harness.seed()
    harness.repository.make_stale()
    harness.repository.fail_upsert = PoolTimeoutError("QueuePool limit reached")
    harness.mock.handler = lambda _r: Reply(body=FD_SEASON_BODY)
    meta = harness.service.get_season_matches()["meta"]
    assert meta["warning"] == STALE_WARNING + "The database is not available right now"
    assert in_flight(harness.service) is None


def test_an_unexpected_provider_error_is_contained(make: Any) -> None:
    class BrokenProviderError(RuntimeError):
        pass

    harness = make()
    harness.seed()
    harness.repository.make_stale()

    def explode(_request: httpx2.Request) -> Reply:
        raise BrokenProviderError(f"internal detail {TOKEN}")

    harness.mock.handler = explode
    meta = harness.service.get_season_matches()["meta"]
    assert meta["warning"] == STALE_WARNING + "Unexpected BrokenProviderError"
    assert TOKEN not in repr(meta)


# ---- Concurrency: season sync ----


class Gate:
    """Holds the mocked provider inside a request until the test releases it."""

    def __init__(self, reply: Reply | None = None) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.reply = reply or Reply(body=FD_SEASON_BODY)

    def __call__(self, _request: httpx2.Request) -> Reply:
        self.entered.set()
        assert self.release.wait(10), "the test never released the request"
        return self.reply


THREADS = 8


def test_concurrent_syncs_share_one_request_and_one_write(make: Any) -> None:
    gate = Gate()
    harness = make(gate)
    threads, results = run_in_threads(THREADS, harness.service.get_season_matches)
    assert gate.entered.wait(5)
    wait_for_waiters(in_flight(harness.service), THREADS - 1)
    gate.release.set()
    join_all(threads)
    assert len(harness.mock.requests) == 1
    assert harness.repository.upserts == 1
    for result in results:
        assert not isinstance(result, BaseException)
        assert result["meta"]["source"] == "live"
        assert len(result["matches"]) == 6
    assert in_flight(harness.service) is None


def test_a_failed_sync_reaches_every_waiter_and_is_cleaned_up(make: Any) -> None:
    gate = Gate(Reply(status=403, body=FORBIDDEN))
    harness = make(gate)
    threads, results = run_in_threads(THREADS, harness.service.get_season_matches)
    assert gate.entered.wait(5)
    wait_for_waiters(in_flight(harness.service), THREADS - 1)
    gate.release.set()
    join_all(threads)
    assert len(harness.mock.requests) == 1
    for result in results:
        assert isinstance(result, AppError)
        assert result.message.endswith("refused access: The resource you are looking for is restricted.")
    assert in_flight(harness.service) is None
    harness.mock.handler = refuse  # and the cooldown now protects the provider
    app_error(harness.service.get_season_matches)


def test_a_timed_out_waiter_leaves_the_owners_request_alone(make: Any) -> None:
    gate = Gate()
    harness = make(gate, wait_timeout_seconds=0.05)
    owner_threads, owner_results = run_in_threads(1, harness.service.get_season_matches)
    assert gate.entered.wait(5)
    owner_future = in_flight(harness.service)

    harness.repository.make_stale()  # nothing is stored yet; the waiter sees an empty cache
    error = app_error(harness.service.get_season_matches)  # gives up after 0.05 s
    assert (error.status_code, error.message) == (
        503,
        "Football data is unavailable right now. football-data.org timed out",
    )
    assert in_flight(harness.service) is owner_future  # still the owner's
    assert harness.service._sync[SCOPE_KEY].last_error is None  # a wait is not a provider failure

    gate.release.set()
    join_all(owner_threads)
    assert not isinstance(owner_results[0], BaseException)
    assert owner_results[0]["meta"]["source"] == "live"
    assert in_flight(harness.service) is None
    assert len(harness.mock.requests) == 1


def test_an_interrupted_owner_still_releases_its_waiters(make: Any) -> None:
    class Interrupted(BaseException):
        pass

    entered, release = threading.Event(), threading.Event()

    def interrupted(_request: httpx2.Request) -> Reply:
        entered.set()
        assert release.wait(10)
        raise Interrupted

    harness = make(interrupted)
    threads, results = run_in_threads(3, harness.service.get_season_matches)
    assert entered.wait(5)
    wait_for_waiters(in_flight(harness.service), 2)
    release.set()
    join_all(threads)
    assert sum(isinstance(result, Interrupted) for result in results) == 1
    waiters = [result for result in results if isinstance(result, AppError)]
    assert len(waiters) == 2
    assert all(error.message == "football-data.org sync was interrupted" for error in waiters)
    assert in_flight(harness.service) is None


def test_the_service_lock_is_free_while_the_provider_is_called(make: Any) -> None:
    gate = Gate()
    harness = make(gate)
    threads, _results = run_in_threads(1, harness.service.get_season_matches)
    assert gate.entered.wait(5)
    assert harness.service._lock.acquire(timeout=1)  # another thread can take the lock meanwhile
    harness.service._lock.release()
    assert harness.service.get_provider_status()["lastError"] is None  # status reads do not block
    gate.release.set()
    join_all(threads)


# ---- Concurrency: head-to-head ----


def test_concurrent_head_to_head_for_one_pair_shares_one_request(make: Any) -> None:
    harness = make()
    season = harness.seed()
    target = next(m for m in season if m["externalMatchId"] == 500005)
    gate = Gate(Reply(body=H2H_BODY))
    harness.mock.handler = gate
    threads, results = run_in_threads(THREADS, lambda: harness.service.get_head_to_head(target, season))
    assert gate.entered.wait(5)
    key = next(iter(harness.service._h2h_in_flight))
    wait_for_waiters(harness.service._h2h_in_flight[key], THREADS - 1)
    gate.release.set()
    join_all(threads)
    assert len(harness.mock.requests) == 1
    assert all(not isinstance(r, BaseException) and r["source"] == "live" for r in results)
    assert harness.service._h2h_in_flight == {}


def test_concurrent_head_to_head_for_different_pairs_runs_separately(make: Any) -> None:
    harness = make()
    season = harness.seed()
    barrier = threading.Barrier(4, timeout=5)

    def all_at_once(_request: httpx2.Request) -> Reply:
        barrier.wait()  # proves the four requests are in flight together
        return Reply(body={"matches": []})

    harness.mock.handler = all_at_once
    pairs = [{**season[0], "homeTeamId": 100 + i, "awayTeamId": 200 + i, "externalMatchId": 900 + i} for i in range(4)]
    index = iter(range(4))
    lock = threading.Lock()

    def lookup() -> Any:
        with lock:
            pair = pairs[next(index)]
        return harness.service.get_head_to_head(pair, season)

    threads, results = run_in_threads(4, lookup)
    join_all(threads)
    assert len(harness.mock.requests) == 4
    assert all(not isinstance(r, BaseException) and r["source"] == "live" for r in results)
    assert len(harness.service._h2h_cache) == 4


def test_a_failed_head_to_head_reaches_every_waiter_who_each_fall_back(make: Any) -> None:
    harness = make()
    season = harness.seed()
    target = next(m for m in season if m["externalMatchId"] == 500005)
    gate = Gate(Reply(status=403, body=FORBIDDEN))
    harness.mock.handler = gate
    threads, results = run_in_threads(THREADS, lambda: harness.service.get_head_to_head(target, season))
    assert gate.entered.wait(5)
    wait_for_waiters(next(iter(harness.service._h2h_in_flight.values())), THREADS - 1)
    gate.release.set()
    join_all(threads)
    assert len(harness.mock.requests) == 1
    assert all(r == {"matches": None, "source": "unavailable"} for r in results)
    assert harness.service._h2h_in_flight == {}


def test_a_timed_out_head_to_head_waiter_falls_back_and_leaves_the_owner_alone(make: Any) -> None:
    harness = make(wait_timeout_seconds=0.05)
    season = harness.seed()
    target = next(m for m in season if m["externalMatchId"] == 500005)
    gate = Gate(Reply(body=H2H_BODY))
    harness.mock.handler = gate
    threads, results = run_in_threads(1, lambda: harness.service.get_head_to_head(target, season))
    assert gate.entered.wait(5)
    owner_future = next(iter(harness.service._h2h_in_flight.values()))
    assert harness.service.get_head_to_head(target, season) == {"matches": None, "source": "unavailable"}
    assert next(iter(harness.service._h2h_in_flight.values())) is owner_future
    gate.release.set()
    join_all(threads)
    assert not isinstance(results[0], BaseException)
    assert results[0]["source"] == "live"
    assert harness.service._h2h_in_flight == {}


def test_concurrent_requests_never_exceed_the_rate_limit(make: Any) -> None:
    harness = make(football_data_org_requests_per_minute=5)
    season = harness.seed()  # 1 of 5 used
    release = threading.Event()

    def held(_request: httpx2.Request) -> Reply:
        assert release.wait(10)
        return Reply(body={"matches": []})

    harness.mock.handler = held
    pairs = [{**season[0], "homeTeamId": 100 + i, "awayTeamId": 200 + i, "externalMatchId": 900 + i} for i in range(20)]
    counter = iter(range(20))
    lock = threading.Lock()

    def lookup() -> Any:
        with lock:
            pair = pairs[next(counter)]
        return harness.service.get_head_to_head(pair, season)

    # 20 pairs at once. Head-to-head may use 5 - 2 (the reserve) = 3 slots; the seeding sync used one.
    threads, results = run_in_threads(20, lookup)
    release.set()
    join_all(threads)
    assert len(harness.mock.requests) == 2
    assert sum(1 for r in results if not isinstance(r, BaseException) and r["source"] == "live") == 2
    assert harness.service.provider.quota()["usedThisMinute"] == 3
    harness.repository.make_stale()
    harness.mock.handler = lambda _r: Reply(body=FD_SEASON_BODY)
    assert harness.service.get_season_matches()["meta"]["source"] == "live"  # the reserve was kept
