"""Serves the Python API on the protected test database, for checking the frontend by hand.

Accounts and predictions created while trying the app must never reach the development
database, so this serves the API from against_the_odds_test instead, through the same
safeguards as the database tests (tests/database_lifecycle.py): every guard check, the shared
lock for as long as the server runs, and freshly recreated tables. Matches come from the
fictional fixtures provider (no request leaves the machine), and the login tokens are signed
with the synthetic test secret. Run from backend/, never while database tests run, and stop
it with Ctrl+C (the lock is released and the engine closed on the way out):

    APP_ENV=test PYTHONPATH=. uv run --locked python tests/serve_test_api.py [--port 8000] [--season 2026]

Point the frontend at it with VITE_API_URL in client/.env (http://localhost:<port>).
"""

import argparse

import uvicorn
from api_support import api_settings
from database_lifecycle import ProtectedTestDatabase

from app.config import Settings
from app.main import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--season", type=int, default=2026, help="the fictional season (its statuses follow today's date)"
    )
    arguments = parser.parse_args()

    database_settings = Settings()  # the environment first, then backend/.env
    if database_settings.app_env != "test":
        raise SystemExit("Run with APP_ENV=test: the server uses only the protected test database")
    # Synthetic settings (test secret, synthetic token, the Vite origin): nothing from backend/.env.
    app_settings = api_settings(
        football_provider="fixtures",
        football_sync_enabled=True,  # the fixtures provider generates the season locally
        football_season=arguments.season,
    )

    lifecycle = ProtectedTestDatabase(database_settings)
    lifecycle.start()
    try:
        lifecycle.reset_schema()
        app = create_app(app_settings, database=lifecycle.database)
        # The flags of the documented start command: no Server header, no proxy headers, no access log.
        uvicorn.run(
            app, host="127.0.0.1", port=arguments.port, server_header=False, proxy_headers=False, access_log=False
        )
    finally:
        lifecycle.stop()


if __name__ == "__main__":
    main()
