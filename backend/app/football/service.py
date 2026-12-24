"""The football data service: a port of server/src/services/footballService.js.

Caching and orchestration on top of the providers; only the providers talk to external APIs.

- One request returns every match of the season. Matches are upserted into PostgreSQL, which
  doubles as the cache, scoped by provider, competition (league_id) and season, so providers
  and the fictional development data never mix.
- The provider is called again only when the stored copy is older than the TTL (60 minutes).
- Head-to-head history is fetched per pairing on demand and cached in memory for 12 hours.
- Simultaneous requests share one provider call (season sync, and each head-to-head pairing).
- If the provider fails, the last stored copy of the same provider, competition and season is
  served, marked stale. Providers, seasons and data sources are never switched automatically,
  and no match data is invented.

FOOTBALL_SYNC_ENABLED (false by default, and false while Express is the live backend): when it
is off, the service never calls a provider and never writes matches, including the fixtures
provider. Fresh data is served as usual, stale data is served with a warning, an empty cache is
unavailable, and head-to-head goes straight to its fallback. It is not recorded as a failure.

Threads: FastAPI runs synchronous endpoints in a thread pool, where Express has one event loop.
All shared state (sync state per scope, the head-to-head cache, in-flight requests) is guarded
by one lock, which is never held during network or database work. The first caller for a key
does the work in its own thread; the others wait on its Future, for at most
`wait_timeout_seconds`, then fall back as if the request had failed. The in-flight entry is
removed only by its owner, and always. No database connection is held during a provider
request: each repository call opens and returns its own connection.

Errors and logs: failures are logged as one warning line with a safe message, never with a
traceback or the raw exception text (psycopg puts PostgreSQL's DETAIL, which can contain row
contents, into str(error)).
"""

import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Protocol, TypedDict

import httpx2
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from app.config import Settings
from app.db.engine import Database
from app.errors import AppError, service_unavailable
from app.football.http import create_http_client
from app.football.providers import FootballProvider, build_providers
from app.football.rate_limiter import RateLimitSnapshot, wall_clock_ms
from app.js_compat import date_time_ms, is_finite_number, template_value, to_iso_string
from app.matches import repository as match_repository
from app.matches.repository import Match

logger = logging.getLogger(__name__)

FAILURE_BACKOFF_MS: Final = 5 * 60_000  # after a failure, wait up to 5 minutes before retrying
H2H_TTL_MS: Final = 12 * 60 * 60_000
# How long callers wait for another request's season sync or head-to-head fetch. The owner's HTTP
# request ends within 10 seconds (app.football.deadline), but its database work (reading the last
# sync time, the upsert) has no such bound, so this remains the backstop for waiting callers.
WAIT_TIMEOUT_SECONDS: Final = 60.0
SYNC_DISABLED_MESSAGE: Final = "Football data synchronization is disabled on this server"


class Scope(TypedDict):
    provider: str
    leagueId: Any
    season: Any


class MatchRepository(Protocol):
    def get_last_synced_at(self, provider: str, league_id: int, season: int) -> datetime | None: ...
    def upsert_matches(self, matches: Sequence[Mapping[str, object]]) -> int: ...
    def find_matches_by_season(self, provider: str, league_id: int, season: int) -> list[Match]: ...


class DatabaseMatchRepository:
    """The matches repository bound to a Database (each call uses its own connection)."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def get_last_synced_at(self, provider: str, league_id: int, season: int) -> datetime | None:
        return match_repository.get_last_synced_at(self._database, provider, league_id, season)

    def upsert_matches(self, matches: Sequence[Mapping[str, object]]) -> int:
        return match_repository.upsert_matches(self._database, matches)

    def find_matches_by_season(self, provider: str, league_id: int, season: int) -> list[Match]:
        return match_repository.find_matches_by_season(self._database, provider, league_id, season)


@dataclass(frozen=True)
class SyncResult:
    synced: bool
    # A datetime from the database, or (just synced) the ISO string Express builds with new Date().
    last_synced_at: datetime | str | None
    error: AppError | None = None
    count: int | None = None


@dataclass
class _SyncState:
    in_flight: Future[SyncResult] | None = None
    last_failure_at: float = 0
    retry_after_ms: float = 0
    last_error: AppError | None = None


@dataclass(frozen=True)
class _CachedMeetings:
    matches: list[Mapping[str, Any]]
    fetched_at: float


def safe_message(error: BaseException) -> str:
    """A message that is safe to show and log: never PostgreSQL's DETAIL or a raw exception text."""
    if isinstance(error, AppError):
        return error.message
    if isinstance(error, DBAPIError):
        # The primary message is what node-postgres puts in error.message (Express shows it);
        # the DETAIL line, which can repeat row values, is left out.
        primary = getattr(getattr(error.orig, "diag", None), "message_primary", None)
        return primary if isinstance(primary, str) and primary else "The database refused the request"
    if isinstance(error, SQLAlchemyError):
        return "The database is not available right now"
    return f"Unexpected {type(error).__name__}"


def _as_app_error(error: Exception) -> AppError:
    # Express keeps the raw error; its status is then undefined (shown as 503) and it has no
    # retry-after, so wrapping it as a 503 without one behaves the same.
    return error if isinstance(error, AppError) else AppError(503, safe_message(error))


def _same_pairing(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    return (a.get("homeTeamId") == b.get("homeTeamId") and a.get("awayTeamId") == b.get("awayTeamId")) or (
        a.get("homeTeamId") == b.get("awayTeamId") and a.get("awayTeamId") == b.get("homeTeamId")
    )


def _scope_key(scope: Mapping[str, Any]) -> str:
    return f"{scope['provider']}:{template_value(scope['leagueId'])}:{template_value(scope['season'])}"


class FootballService:
    def __init__(
        self,
        settings: Settings,
        repository: MatchRepository,
        *,
        client: httpx2.Client | None = None,
        providers: Mapping[str, FootballProvider] | None = None,
        clock: Callable[[], float] = wall_clock_ms,
        monotonic: Callable[[], float] = time.monotonic,
        wait_timeout_seconds: float = WAIT_TIMEOUT_SECONDS,
    ) -> None:
        """`client` and `providers` are injected by tests (a MockTransport client, fake providers).

        Without them the service creates its own HTTP client and closes it in close().
        """
        self._settings = settings
        self._repository = repository
        self._clock = clock
        self._wait_timeout = wait_timeout_seconds
        self._owned_client: httpx2.Client | None = None
        if providers is None:
            if client is None:
                client = self._owned_client = create_http_client()
            providers = build_providers(settings, client, clock=clock, monotonic=monotonic)
        self._provider = providers[settings.football_provider]
        self._lock = threading.Lock()
        self._sync: dict[str, _SyncState] = {}
        self._h2h_cache: dict[str, _CachedMeetings] = {}
        self._h2h_in_flight: dict[str, Future[list[Mapping[str, Any]]]] = {}

    def close(self) -> None:
        if self._owned_client is not None:
            self._owned_client.close()

    @property
    def provider(self) -> FootballProvider:
        return self._provider

    def active_scope(self) -> Scope:
        """The provider, competition and season currently served."""
        competition = self._provider.active_competition(self._settings.football_season)
        return {"provider": self._provider.id, "leagueId": competition["leagueId"], "season": competition["season"]}

    # ---- Season sync ----

    def _sync_if_stale(self) -> SyncResult:
        """Syncs the active season into the database if the stored copy is stale."""
        provider, scope = self._provider, self.active_scope()
        last_synced_at = self._repository.get_last_synced_at(scope["provider"], scope["leagueId"], scope["season"])
        ttl_ms = self._settings.football_cache_ttl_minutes * 60_000
        if last_synced_at is not None and self._clock() - date_time_ms(last_synced_at) < ttl_ms:
            return SyncResult(synced=False, last_synced_at=last_synced_at)
        if not self._settings.football_sync_enabled:
            return SyncResult(synced=False, last_synced_at=last_synced_at, error=AppError(503, SYNC_DISABLED_MESSAGE))
        if not provider.is_configured():
            return SyncResult(
                synced=False, last_synced_at=last_synced_at, error=AppError(503, provider.missing_config_message())
            )

        with self._lock:
            state = self._sync.setdefault(_scope_key(scope), _SyncState())
            # Recently failed? Don't hammer the provider; use whatever we have.
            if state.last_error is not None and self._clock() - state.last_failure_at < state.retry_after_ms:
                return SyncResult(synced=False, last_synced_at=last_synced_at, error=state.last_error)
            future = state.in_flight
            is_owner = future is None
            if future is None:
                future = state.in_flight = Future()

        if is_owner:
            self._run_sync(provider, scope, state, future, last_synced_at)
        try:
            return future.result(timeout=self._wait_timeout)
        except FutureTimeoutError:
            # Only this caller gives up; the owner still finishes and clears its own entry.
            return SyncResult(
                synced=False, last_synced_at=last_synced_at, error=AppError(503, f"{provider.name} timed out")
            )

    def _run_sync(
        self,
        provider: FootballProvider,
        scope: Scope,
        state: _SyncState,
        future: Future[SyncResult],
        last_synced_at: datetime | None,
    ) -> None:
        result: SyncResult | None = None
        try:
            matches = provider.fetch_season(scope["season"])  # no database connection is held here
            self._repository.upsert_matches(matches)  # one transaction: all or nothing
            with self._lock:
                state.last_error = None
            synced_at = to_iso_string(datetime.fromtimestamp(self._clock() / 1000, UTC))
            result = SyncResult(synced=True, last_synced_at=synced_at, count=len(matches))
        except Exception as raised:
            error = _as_app_error(raised)
            with self._lock:
                state.last_failure_at = self._clock()
                retry_after = error.retry_after_seconds
                state.retry_after_ms = (
                    min(FAILURE_BACKOFF_MS, retry_after * 1000) if is_finite_number(retry_after) else FAILURE_BACKOFF_MS
                )
                state.last_error = error
            logger.warning("[football] %s sync failed: %s", provider.name, error.message)
            result = SyncResult(synced=False, last_synced_at=last_synced_at, error=error)
        finally:
            with self._lock:
                if state.in_flight is future:
                    state.in_flight = None
            if result is not None:
                future.set_result(result)
            else:  # interrupted (KeyboardInterrupt, SystemExit): waiters must not hang
                future.set_exception(AppError(503, f"{provider.name} sync was interrupted"))

    def _provider_info(self) -> dict[str, Any]:
        provider = self._provider
        return {"id": provider.id, "name": provider.name, "url": provider.url, "attribution": provider.attribution}

    def _build_meta(self, result: SyncResult) -> dict[str, Any]:
        provider = self._provider
        source = "fixtures" if provider.id == "fixtures" else ("live" if result.synced else "cache")
        meta: dict[str, Any] = {
            "source": source,
            "provider": self._provider_info(),
            "lastSyncedAt": result.last_synced_at,
            "season": self._settings.football_season,
        }
        if result.error is not None:
            meta["stale"] = True
            meta["warning"] = f"Showing the last saved data from {provider.name}. {result.error.message}"
        return meta

    def get_season_matches(self) -> dict[str, Any]:
        """All matches of the active provider, competition and season, plus where they came from."""
        result = self._sync_if_stale()
        scope = self.active_scope()
        matches = self._repository.find_matches_by_season(scope["provider"], scope["leagueId"], scope["season"])
        if not matches:
            if result.error is not None:
                status = 429 if result.error.status_code == 429 else 503
                raise AppError(status, f"Football data is unavailable right now. {result.error.message}")
            raise service_unavailable(f"No fixtures were found for season {template_value(scope['season'])}.")
        return {"matches": matches, "meta": self._build_meta(result)}

    # ---- Head-to-head ----

    def get_head_to_head(self, match: Mapping[str, Any], season_matches: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Head-to-head history of the two teams of `match`.

        Returns {matches, source} with source live, cache, season or fixtures, or
        {matches: None, source: "unavailable"}. The prediction engine ignores meetings after
        the match's kickoff and redistributes the factor's weight when there are none.
        """
        provider = self._provider
        fetch = provider.fetch_head_to_head
        if fetch is None:
            return {"matches": season_matches, "source": "fixtures"}  # meetings within the generated season

        pair = "-".join(template_value(team) for team in sorted([match["homeTeamId"], match["awayTeamId"]]))
        scope = {"provider": provider.id, "leagueId": match.get("leagueId"), "season": match.get("season")}
        key = f"{_scope_key(scope)}:{pair}"
        with self._lock:
            cached = self._h2h_cache.get(key)
        if cached is not None and self._clock() - cached.fetched_at < H2H_TTL_MS:
            return {"matches": cached.matches, "source": "cache"}

        def fallback() -> dict[str, Any]:
            if cached is not None:
                return {"matches": cached.matches, "source": "cache"}
            same_season = [
                other
                for other in season_matches
                if other.get("id") != match.get("id")
                and ("homeScore" not in other or other["homeScore"] is not None)  # JavaScript: !== null
                and _same_pairing(other, match)
            ]
            return (
                {"matches": same_season, "source": "season"}
                if same_season
                else {"matches": None, "source": "unavailable"}
            )

        if not self._settings.football_sync_enabled or not provider.is_configured():
            return fallback()

        with self._lock:
            future = self._h2h_in_flight.get(key)
            is_owner = future is None
            if future is None:
                future = self._h2h_in_flight[key] = Future()
        if is_owner:
            self._run_head_to_head(fetch, match, key, future)
        try:
            meetings = future.result(timeout=self._wait_timeout)
        except FutureTimeoutError:
            logger.warning("[football] %s head-to-head unavailable: %s timed out", provider.name, provider.name)
            return fallback()
        except Exception as error:
            logger.warning("[football] %s head-to-head unavailable: %s", provider.name, safe_message(error))
            return fallback()
        return {"matches": meetings, "source": "live"}

    def _run_head_to_head(
        self,
        fetch: Callable[[Mapping[str, Any]], Sequence[Mapping[str, Any]]],
        match: Mapping[str, Any],
        key: str,
        future: Future[list[Mapping[str, Any]]],
    ) -> None:
        meetings: list[Mapping[str, Any]] | None = None
        failure: BaseException | None = None
        try:
            meetings = [meeting for meeting in fetch(match) if _same_pairing(meeting, match)]
            with self._lock:
                self._h2h_cache[key] = _CachedMeetings(meetings, self._clock())
        except Exception as error:
            failure = error
        finally:
            with self._lock:
                if self._h2h_in_flight.get(key) is future:
                    del self._h2h_in_flight[key]
            if meetings is not None:
                future.set_result(meetings)
            else:
                future.set_exception(failure or AppError(503, f"{self._provider.name} head-to-head was interrupted"))

    # ---- Provider description ----

    def get_provider_info(self) -> dict[str, Any]:
        """Public description of the active provider (for the footer and attribution)."""
        competition = self._provider.active_competition(self._settings.football_season)
        return {
            **self._provider_info(),
            "competition": competition["code"],
            "leagueId": competition["leagueId"],
            "season": competition["season"],
            "configured": self._provider.is_configured(),
        }

    def get_provider_status(self) -> dict[str, Any]:
        """Snapshot for the health endpoint. Never includes credentials."""
        with self._lock:
            state = self._sync.get(_scope_key(self.active_scope()))
            last_error = state.last_error if state is not None else None
        rate_limit: RateLimitSnapshot | None = self._provider.quota()
        return {
            **self.get_provider_info(),
            "cacheTtlMinutes": self._settings.football_cache_ttl_minutes,
            "rateLimit": rate_limit,
            "lastError": last_error.message if last_error is not None else None,
        }
