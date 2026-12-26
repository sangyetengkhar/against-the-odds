"""Application settings.

This is the only module that reads application settings from the environment (and from
backend/.env when it exists). Everything else receives a Settings object, which keeps
configuration explicit and easy to test. (The database safety checks also inspect libpq's own
PG* variables, because libpq reads those directly.)

The football settings mirror server/src/config/env.js, with the same names and defaults. One
deliberate difference: Express silently replaces an invalid number (FOOTBALL_SEASON=abc or 0)
with the default, while this module refuses it, so a typo cannot quietly select another season.
An unset or empty variable still means the default, as in Express.
"""

import os
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, PositiveInt, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.auth.tokens import token_lifetime_seconds
from app.js_compat import trim

BACKEND_DIR = Path(__file__).resolve().parent.parent


class ConfigurationError(RuntimeError):
    """A setting the application cannot start with. The message never contains its value."""


AppEnv = Literal["development", "test", "production"]

# API-Football is not available here: the Python backend omits that adapter because nothing
# uses it (production and development use football-data.org). Existing database rows from it are
# kept, and stay separate because every query is scoped by provider.
FootballProvider = Literal["football-data", "fixtures"]

# football-data.org competition codes and their numeric ids (the id is stored as league_id).
COMPETITION_IDS = {"PL": 2021}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # An empty variable means "use the default", as `process.env.X || default` does in Express.
        env_ignore_empty=True,
        # Validation errors never repeat the rejected value: a mistyped variable could hold a
        # secret (a connection string or token pasted into the wrong name), and these errors are
        # printed in tracebacks when the application fails to start.
        hide_input_in_errors=True,
    )

    # APP_ENV: development (default), test or production.
    app_env: AppEnv = "development"

    # Connection strings are secrets: SecretStr keeps them out of reprs, logs and error output.
    # Development connects with DATABASE_URL. Tests use only TEST_DATABASE_URL, through the test
    # database guard and lock; DATABASE_URL is then read only to refuse a test URL that points
    # at the development database. See app.db.engine for the rules each one must meet.
    database_url: SecretStr | None = None
    test_database_url: SecretStr | None = None

    # Which football data provider to use. There is no automatic fallback to another provider or
    # to fictional data: "fixtures" must be chosen explicitly.
    football_provider: FootballProvider = "football-data"
    football_competition: str = "PL"
    # Defaults to the id of FOOTBALL_COMPETITION in COMPETITION_IDS.
    football_competition_id: PositiveInt | None = None
    # The year the season starts (2026 = 2026/27). Years after 9998 cannot be represented by
    # Python's datetime, which the fixtures provider needs.
    football_season: Annotated[int, Field(ge=1, le=9998)] = 2026
    # How long synced fixtures are considered fresh before the provider is called again.
    football_cache_ttl_minutes: PositiveInt = 60

    football_data_org_token: SecretStr | None = None
    football_data_org_base_url: str = "https://api.football-data.org/v4"
    football_data_org_requests_per_minute: PositiveInt = 10  # the free plan's limit

    # While Express is the live backend, only Express calls football-data.org and writes synced
    # matches. Python never syncs unless this is explicitly enabled.
    football_sync_enabled: bool = False

    # CLIENT_ORIGIN: the browser origins allowed by CORS, comma-separated (as in Express).
    client_origin: str = "http://localhost:5173"

    # JWT_SECRET signs the login tokens (HS256). Required when the application starts (any
    # environment; tests pass synthetic secrets) and at least 32 bytes long. Never the
    # production secret outside production.
    jwt_secret: SecretStr | None = None
    # JWT_EXPIRES_IN: how long a token is valid, in the format of Express's `ms` package
    # ("7d", "12h", "90m"; a bare number means milliseconds). Checked here, so an invalid value
    # stops the application at startup instead of failing every login.
    jwt_expires_in: str = "7d"

    # TRUSTED_PROXY_HOPS: how many reverse proxies in front of the application may be trusted to
    # report the client's address in X-Forwarded-For. The default 0 ignores the header and uses
    # the connection's own address. Render needs 3 (measured); with 2 or more, the chain must also
    # look like Render's, or the connection's address is used (app/api/client_address.py). Use 1
    # only behind one proxy that always appends the header: otherwise a client could choose the
    # address the login rate limit counts. Uvicorn's own proxy-header handling stays off.
    trusted_proxy_hops: Annotated[int, Field(ge=0, le=10)] = 0

    # LOCK_STARTED_MATCHES: refuse new or changed predictions once a match has kicked off.
    # Read as env.js reads it: unset or empty means true; otherwise only 1, true and yes
    # (any case) are true, and every other value (0, false, on...) is false.
    lock_started_matches: bool = True

    @field_validator("football_provider", mode="before")
    @classmethod
    def _normalise_provider(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        provider = value.strip().lower()
        if provider == "api-football":
            raise ValueError(
                "FOOTBALL_PROVIDER=api-football is not supported by the Python backend (the unused "
                "API-Football adapter was omitted). Use football-data or fixtures."
            )
        return provider

    @field_validator("lock_started_matches", mode="before")
    @classmethod
    def _express_boolean(cls, value: object) -> object:
        if value is None or value == "":
            return True
        if isinstance(value, bool):
            return value
        return str(value).lower() in ("1", "true", "yes")

    @field_validator("jwt_expires_in")
    @classmethod
    def _check_expires_in(cls, value: str) -> str:
        token_lifetime_seconds(value)  # raises ValueError (without the value) when invalid
        return value

    @field_validator("football_competition", mode="before")
    @classmethod
    def _normalise_competition(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _resolve_competition_id(self) -> Self:
        if self.football_competition_id is None:
            self.football_competition_id = COMPETITION_IDS.get(self.football_competition)
        if self.football_provider == "football-data" and self.football_competition_id is None:
            raise ValueError(f'Set FOOTBALL_COMPETITION_ID for competition "{self.football_competition}"')
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def client_origins(self) -> tuple[str, ...]:
        """CLIENT_ORIGIN split as Express does: split(','), trim each part, drop empty ones."""
        return tuple(origin for part in self.client_origin.split(",") if (origin := trim(part)))

    @property
    def docs_enabled(self) -> bool:
        """The interactive API documentation exists only in development (Express has none)."""
        return self.app_env == "development"


# Loopback hosts whose plain-HTTP origins production still accepts in CLIENT_ORIGIN: a page
# served from the operator's own machine (the release rehearsal runs the frontend there). Every
# other origin must use HTTPS.
_LOOPBACK_ORIGIN_HOSTS = ("localhost", "127.0.0.1", "::1")


def _is_valid_origin(origin: str) -> bool:
    """A browser origin as CORS compares it: scheme://host[:port], nothing else."""
    try:
        parts = urlsplit(origin)
        port = parts.port
    except ValueError:
        return False
    if parts.path or parts.query or parts.fragment or "@" in parts.netloc or "*" in origin or not parts.hostname:
        return False
    if origin != f"{parts.scheme}://{parts.netloc}" or (port is not None and not 1 <= port <= 65535):
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and parts.hostname in _LOOPBACK_ORIGIN_HOSTS


def production_problems(settings: Settings) -> list[str]:
    """What stops the application from starting with APP_ENV=production (names only, never values).

    The database URL has its own rules (app.db.production) and JWT_SECRET is checked when the token
    service is created; these are the other settings production must set on purpose.
    """
    if not settings.is_production:
        return []
    explicit = settings.model_fields_set
    problems = []
    if settings.database_url is None:
        problems.append("DATABASE_URL must be set")
    if settings.test_database_url is not None:
        problems.append("TEST_DATABASE_URL must not be set")
    if settings.jwt_secret is None:
        problems.append("JWT_SECRET must be set")
    if "client_origin" not in explicit:
        problems.append("CLIENT_ORIGIN must be set to the frontend's origin")
    elif not settings.client_origins or not all(_is_valid_origin(origin) for origin in settings.client_origins):
        problems.append("CLIENT_ORIGIN must list origins such as https://example.app (HTTPS, no path)")
    if "trusted_proxy_hops" not in explicit:
        problems.append("TRUSTED_PROXY_HOPS must be set explicitly (see the release checklist)")
    if settings.football_provider != "football-data":
        problems.append("FOOTBALL_PROVIDER must be football-data (the fixtures provider is fictional data)")
    if urlsplit(settings.football_data_org_base_url).scheme != "https":
        problems.append("FOOTBALL_DATA_ORG_BASE_URL must use HTTPS")
    if settings.football_sync_enabled and settings.football_data_org_token is None:
        problems.append("FOOTBALL_DATA_ORG_TOKEN must be set when FOOTBALL_SYNC_ENABLED is true")
    return problems


def check_production_settings(settings: Settings) -> None:
    """Raises ConfigurationError, naming every problem, when production settings are incomplete."""
    problems = production_problems(settings)
    if problems:
        raise ConfigurationError("Production settings are incomplete: " + "; ".join(problems))


def load_settings(environ: Mapping[str, str] = os.environ) -> Settings:
    """The application's settings. In production only the process environment counts.

    backend/.env is for local development and tests: it names the development and test
    databases. A production process never reads it, even when one exists beside the code (a
    checkout on a developer's machine, a rehearsal), so its values can never fill a gap in the
    production configuration; the startup checks then report what is missing instead.
    """
    if environ.get("APP_ENV") == "production":
        return Settings(_env_file=None)
    return Settings()


@lru_cache
def get_settings() -> Settings:
    return load_settings()
