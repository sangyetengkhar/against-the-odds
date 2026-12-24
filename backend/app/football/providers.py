"""The football data providers: a port of server/src/services/providers/index.js.

  football-data  (default) football-data.org: current-season Premier League on the free plan
  fixtures       fictional, clearly labelled development data, only when chosen explicitly

The API-Football adapter is omitted (approved): FOOTBALL_PROVIDER=api-football is refused by
the settings, and its existing database rows stay isolated by their provider scope. Every
provider returns matches in the same internal shape, and there is no automatic switching
between providers.
"""

import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

import httpx2

from app.config import Settings
from app.football.dev_fixtures import fixtures_provider
from app.football.football_data_org import FootballDataProvider
from app.football.rate_limiter import RateLimitSnapshot, wall_clock_ms

type HeadToHeadFetcher = Callable[[Mapping[str, Any]], Sequence[Mapping[str, Any]]]


class FootballProvider(Protocol):
    @property
    def id(self) -> str: ...
    @property
    def name(self) -> str: ...
    @property
    def url(self) -> str | None: ...
    @property
    def attribution(self) -> str: ...
    def is_configured(self) -> bool: ...
    def missing_config_message(self) -> str: ...
    def active_competition(self, season: int) -> Mapping[str, Any]: ...
    def fetch_season(self, season: int) -> Sequence[Mapping[str, Any]]: ...
    @property
    def fetch_head_to_head(self) -> HeadToHeadFetcher | None:
        """None when head-to-head comes from the season itself (the fixtures provider)."""

    def quota(self) -> RateLimitSnapshot | None: ...


def build_providers(
    settings: Settings,
    client: httpx2.Client,
    *,
    clock: Callable[[], float] = wall_clock_ms,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, FootballProvider]:
    return {
        "football-data": FootballDataProvider(settings, client, clock=clock, monotonic=monotonic),
        "fixtures": fixtures_provider,
    }
