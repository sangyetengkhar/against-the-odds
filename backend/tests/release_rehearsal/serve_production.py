"""Starts the API exactly as render.yaml does, against the disposable rehearsal database.

    uv run --locked python tests/release_rehearsal/serve_production.py <dir> [--port 8000]

APP_ENV=production with synthetic values only: the rehearsal server's URL (verify-full, its own
CA), a synthetic JWT secret, CLIENT_ORIGIN for the local frontend, and football sync enabled
against https://localhost:9 where nothing listens, so the provider-failure path runs for real
and no request leaves this machine. The environment is built from scratch: nothing from the
shell reaches the process except PATH and HOME, and every setting backend/.env holds is set here
explicitly, so its development values cannot apply (TEST_DATABASE_URL among them, which the
production checks would refuse).

The start command is render.yaml's, except that it binds 127.0.0.1 instead of 0.0.0.0.
"""

import argparse
import os
from pathlib import Path

JWT_SECRET = "synthetic-jwt-secret-for-the-release-rehearsal-only"  # noqa: S105 - synthetic, 51 bytes
PROVIDER_TOKEN = "synthetic-football-token-not-real"  # noqa: S105 - never sent anywhere real
CLIENT_ORIGIN = "http://localhost:5173"


def rehearsal_values(directory: Path) -> dict[str, str]:
    values = {}
    for line in (directory / "rehearsal.env").read_text().splitlines():
        name, _, value = line.partition("=")
        values[name] = value
    return values


def production_environment(directory: Path, port: int) -> dict[str, str]:
    values = rehearsal_values(directory)
    environ = {
        "PATH": os.environ["PATH"],
        "APP_ENV": "production",
        "PORT": str(port),
        "DATABASE_URL": values["REHEARSAL_DATABASE_URL"],
        "JWT_SECRET": JWT_SECRET,
        "JWT_EXPIRES_IN": "7d",
        "CLIENT_ORIGIN": CLIENT_ORIGIN,
        "TRUSTED_PROXY_HOPS": "3",
        "FOOTBALL_PROVIDER": "football-data",
        "FOOTBALL_DATA_ORG_TOKEN": PROVIDER_TOKEN,
        "FOOTBALL_DATA_ORG_BASE_URL": "https://localhost:9/v4",
        "FOOTBALL_COMPETITION": "PL",
        "FOOTBALL_SEASON": "2026",
        "FOOTBALL_CACHE_TTL_MINUTES": "60",
        "FOOTBALL_SYNC_ENABLED": "true",
        "LOCK_STARTED_MATCHES": "true",
    }
    if "HOME" in os.environ:
        environ["HOME"] = os.environ["HOME"]
    return environ


def start_command(port: int) -> list[str]:
    return [
        "uv",
        "run",
        "--no-sync",
        "uvicorn",
        "app.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--workers",
        "1",
        "--no-server-header",
        "--no-access-log",
        "--no-proxy-headers",
    ]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--port", type=int, default=8000)
    arguments = parser.parse_args()
    os.chdir(Path(__file__).resolve().parents[2])
    os.execvpe("uv", start_command(arguments.port), production_environment(arguments.directory, arguments.port))  # noqa: S606, S607 - uv from PATH, as on Render


if __name__ == "__main__":
    main()
