"""Application settings.

This is the only module that reads application settings from the environment (and from
backend/.env when it exists). Everything else receives a Settings object, which keeps
configuration explicit and easy to test. (The test database guard also inspects libpq's own
PG* variables, because libpq reads those directly.)
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent

AppEnv = Literal["development", "test", "production"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    # APP_ENV: development (default), test or production.
    app_env: AppEnv = "development"

    # Connection strings are secrets: SecretStr keeps them out of reprs, logs and error output.
    # The application does not connect to a database yet. DATABASE_URL is read only so the
    # test database guard can refuse a TEST_DATABASE_URL that points at the same database.
    database_url: SecretStr | None = None
    test_database_url: SecretStr | None = None

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
