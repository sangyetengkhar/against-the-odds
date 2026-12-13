"""Synthetic football-data.org payloads and test doubles for the football tests.

The payloads copy the shape of the v4 API, with made-up clubs (the same ones as the Express
tests). Nothing here contacts football-data.org: providers get an httpx2.MockTransport.
"""

import json
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx2

from app.config import Settings
from app.football.http import create_http_client
from app.football.service import FootballService, MatchRepository
from app.js_compat import date_time_ms
from app.matches.repository import Match

BASE_URL = "https://football-data.invalid/v4"
TOKEN = "synthetic-token-not-real"  # noqa: S105 - a fake token for mocked requests
START_MS = date_time_ms(datetime(2026, 12, 1, 12, 0, tzinfo=UTC))

PL: dict[str, Any] = {
    "id": 2021,
    "name": "Premier League",
    "code": "PL",
    "type": "LEAGUE",
    "emblem": "https://crests.football-data.org/PL.png",
}


def fd_team(team_id: int) -> dict[str, Any]:
    return {
        "id": team_id,
        "name": f"Club {team_id} FC",
        "shortName": f"Club {team_id}",
        "tla": "CLB",
        "crest": f"https://crests.football-data.org/{team_id}.png",
    }


def fd_match(
    match_id: int,
    home_id: int,
    away_id: int,
    utc_date: str,
    status: str,
    home: int | None = None,
    away: int | None = None,
    **extra: Any,
) -> dict[str, Any]:
    return {
        "area": {"id": 2072, "name": "England", "code": "ENG"},
        "competition": PL,
        "season": {"id": 2400, "startDate": "2026-08-21", "endDate": "2027-05-30", "currentMatchday": 15},
        "id": match_id,
        "utcDate": utc_date,
        "status": status,
        "matchday": 1,
        "stage": "REGULAR_SEASON",
        "homeTeam": fd_team(home_id),
        "awayTeam": fd_team(away_id),
        "score": {
            "winner": None,
            "duration": "REGULAR",
            "fullTime": {"home": home, "away": away},
            "halfTime": {"home": None, "away": None},
        },
        **extra,
    }


FD_SEASON = [
    fd_match(500001, 57, 61, "2026-08-21T19:00:00Z", "FINISHED", 2, 1),
    fd_match(500002, 64, 65, "2026-08-22T14:00:00Z", "FINISHED", 0, 0),
    fd_match(500003, 61, 64, "2026-08-29T14:00:00Z", "FINISHED", 1, 3),
    fd_match(500004, 65, 57, "2026-08-30T15:30:00Z", "FINISHED", 2, 2),
    fd_match(500005, 57, 64, "2027-01-10T15:00:00Z", "TIMED"),
    fd_match(500006, 61, 65, "2027-01-11T15:00:00Z", "SCHEDULED"),
]
FD_SEASON_BODY: dict[str, Any] = {
    "filters": {"season": "2026"},
    "resultSet": {"count": 6},
    "competition": PL,
    "matches": FD_SEASON,
}
H2H_BODY: dict[str, Any] = {
    # Deliberately wrong aggregates (the real API's totals were unreliable): they must be ignored.
    "aggregates": {
        "numberOfMatches": 3,
        "homeTeam": {"id": 57, "wins": 0, "draws": 15, "losses": 0},
        "awayTeam": {"id": 64, "wins": 0, "draws": 15, "losses": 0},
    },
    "matches": [
        fd_match(400001, 64, 57, "2025-03-01T15:00:00Z", "FINISHED", 0, 2, season={"startDate": "2024-08-16"}),
        fd_match(400002, 57, 64, "2024-10-05T15:00:00Z", "FINISHED", 1, 1, season={"startDate": "2024-08-16"}),
        fd_match(500005, 57, 64, "2027-01-10T15:00:00Z", "TIMED"),  # the match itself, not played yet
        fd_match(400099, 57, 99, "2024-01-01T15:00:00Z", "FINISHED", 5, 0),  # another pairing: filtered out
    ],
}
FORBIDDEN = {"message": "The resource you are looking for is restricted.", "errorCode": 403}


def football_settings(**changes: Any) -> Settings:
    """Synthetic settings: never read from backend/.env or the environment."""
    values: dict[str, Any] = {
        "football_provider": "football-data",
        "football_season": 2026,
        "football_cache_ttl_minutes": 60,
        "football_data_org_token": TOKEN,
        "football_data_org_base_url": BASE_URL,
        "football_competition": "PL",
        "football_competition_id": 2021,
        "football_data_org_requests_per_minute": 1000,
        "football_sync_enabled": True,
    }
    values.update(changes)
    return Settings(_env_file=None, **values)


class FakeClock:
    """Date.now() in milliseconds, moved by the test. Thread-safe."""

    def __init__(self, start_ms: float = START_MS) -> None:
        self._now = start_ms
        self._lock = threading.Lock()

    def __call__(self) -> float:
        with self._lock:
            return self._now

    def advance(self, milliseconds: float) -> None:
        with self._lock:
            self._now += milliseconds


@dataclass
class Reply:
    status: int = 200
    body: Any = None
    headers: Mapping[str, str] = field(default_factory=dict)
    raw: bytes | None = None  # sent instead of the JSON body


type Handler = Callable[[httpx2.Request], Reply | httpx2.Response]


class MockProvider:
    """Records requests and answers them with a handler; thread-safe."""

    def __init__(self, handler: Handler | None = None) -> None:
        self.handler: Handler = handler or (lambda _request: Reply(body=FD_SEASON_BODY))
        self.requests: list[httpx2.Request] = []
        self._lock = threading.Lock()

    @property
    def urls(self) -> list[str]:
        with self._lock:
            return [str(request.url) for request in self.requests]

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        with self._lock:
            self.requests.append(request)
        reply = self.handler(request)
        if isinstance(reply, httpx2.Response):
            return reply
        headers = {"Content-Type": "application/json", **reply.headers}
        if reply.raw is not None:
            return httpx2.Response(reply.status, content=reply.raw, headers=headers)
        return httpx2.Response(reply.status, content=json.dumps(reply.body).encode(), headers=headers)


def refuse(_request: httpx2.Request) -> Reply:
    raise AssertionError("the provider must not be called")


@dataclass
class InMemoryMatchRepository:
    """A stand-in for the matches repository in unit tests (upserts are all or nothing)."""

    clock: FakeClock
    rows: dict[tuple[str, Any, Any], Match] = field(default_factory=dict)
    last_synced: dict[tuple[str, Any, Any], datetime] = field(default_factory=dict)
    upserts: int = 0
    fail_upsert: Exception | None = None

    def get_last_synced_at(self, provider: str, league_id: int, season: int) -> datetime | None:
        return self.last_synced.get((provider, league_id, season))

    def upsert_matches(self, matches: Sequence[Mapping[str, object]]) -> int:
        self.upserts += 1
        if self.fail_upsert is not None:
            raise self.fail_upsert
        synced = datetime.fromtimestamp(self.clock() / 1000, UTC)
        for match in matches:
            key = (str(match["provider"]), match["externalMatchId"], match["leagueId"])
            self.rows[key] = {"id": len(self.rows) + 1, **match}  # type: ignore[typeddict-item]
            self.last_synced[(str(match["provider"]), match["leagueId"], match["season"])] = synced
        return len(matches)

    def find_matches_by_season(self, provider: str, league_id: int, season: int) -> list[Match]:
        return [
            row
            for row in self.rows.values()
            if row["provider"] == provider and row["leagueId"] == league_id and row["season"] == season
        ]

    def make_stale(self, minutes: float = 120) -> None:
        for key, synced in self.last_synced.items():
            self.last_synced[key] = datetime.fromtimestamp(synced.timestamp() - minutes * 60, UTC)


def build_service(
    repository: MatchRepository,
    transport: Callable[[httpx2.Request], httpx2.Response],
    *,
    clock: FakeClock,
    settings: Settings | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    wait_timeout_seconds: float = 30.0,
) -> tuple[FootballService, httpx2.Client]:
    client = create_http_client(httpx2.MockTransport(transport))
    service = FootballService(
        settings or football_settings(),
        repository,
        client=client,
        clock=clock,
        monotonic=monotonic,
        wait_timeout_seconds=wait_timeout_seconds,
    )
    return service, client


def wait_for_waiters(future: Future[Any] | None, count: int, timeout: float = 5.0) -> None:
    """Blocks until `count` threads are waiting on `future`.

    Reads the Future's condition variable, a CPython implementation detail that has been stable
    since concurrent.futures was added. It lets concurrency tests know every waiter has joined,
    instead of guessing with sleeps.
    """
    assert future is not None, "no request is in flight"
    deadline = time.monotonic() + timeout
    condition: Any = future._condition
    while len(condition._waiters) < count:
        if time.monotonic() > deadline:
            raise AssertionError(f"expected {count} waiting threads, found {len(condition._waiters)}")
        time.sleep(0.001)


def run_in_threads[T](count: int, work: Callable[[], T]) -> tuple[list[threading.Thread], list[T | BaseException]]:
    """Starts `count` threads running `work`; results (or exceptions) fill the returned list in order."""
    results: list[T | BaseException] = [RuntimeError("not finished")] * count

    def run(index: int) -> None:
        try:
            results[index] = work()
        except BaseException as error:  # reported to the test
            results[index] = error

    threads = [threading.Thread(target=run, args=(index,), daemon=True) for index in range(count)]
    for thread in threads:
        thread.start()
    return threads, results


def join_all(threads: Sequence[threading.Thread], timeout: float = 10.0) -> None:
    for thread in threads:
        thread.join(timeout)
        assert not thread.is_alive(), "a thread did not finish"


def iter_chunks(chunks: Sequence[bytes], on_chunk: Callable[[int], None]) -> Iterator[bytes]:
    for index, chunk in enumerate(chunks):
        on_chunk(index)
        yield chunk
