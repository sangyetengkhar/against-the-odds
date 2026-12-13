"""Shared pytest configuration and fixtures.

Unit tests need no database. Tests marked `database` take the `database_settings` fixture:
it skips them unless APP_ENV=test is set. With APP_ENV=test, TEST_DATABASE_URL is required
and every check in app.test_database_guard must pass before a connection is opened.
"""

import pytest

from app.config import Settings


def pytest_configure(config: pytest.Config) -> None:
    # --showlocals prints every local variable in a traceback, which would include the
    # connection string while it is being validated. Refuse it when real URLs may be present.
    if config.getoption("showlocals") and Settings().app_env == "test":
        raise pytest.UsageError(
            "--showlocals is disabled when APP_ENV=test because it would print database connection strings."
        )


@pytest.fixture(scope="session")
def database_settings() -> Settings:
    settings = Settings()  # the environment first, then backend/.env
    if settings.app_env != "test":
        pytest.skip("database tests run only with APP_ENV=test and TEST_DATABASE_URL set")
    return settings
