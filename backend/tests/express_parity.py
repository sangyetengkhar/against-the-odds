"""Helpers shared by the comparisons with the unchanged Express code (repository and football
service parity tests, and the API contract recording check).

Each comparison runs a Node.js script from tests/ with server/ as the working directory (so
env.js loads server/.env) and NODE_ENV=test (so it uses TEST_DATABASE_URL). The script takes the
Express safeguards and the shared test database lock, resets the tables, prints its results as
JSON and releases the lock after its pool has closed. Only then does Python start its own
protected lifecycle on a freshly reset database.
"""

import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from database_lifecycle import ProtectedTestDatabase

from app.config import Settings
from app.js_compat import to_iso_string
from app.test_database_guard import UnsafeTestDatabaseError

SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
START_ATTEMPTS = 10


def run_node_script(script: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Runs a script with Node.js 26 (skips the test without it) and fails if the script fails."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not on PATH (run `nvm use` in the repository root first)")
    version = subprocess.run([node, "--version"], capture_output=True, text=True, check=True).stdout.strip()
    if not version.startswith("v26."):
        pytest.skip(f"the Express comparison needs Node.js 26 (found {version}; run `nvm use` first)")
    completed = subprocess.run(
        [node, str(script), *arguments],
        cwd=SERVER_DIR,  # env.js loads server/.env from the working directory
        env={**os.environ, "NODE_ENV": "test"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    # Express's errors never contain the connection string; only the end of stderr is shown.
    assert completed.returncode == 0, f"the Express script failed:\n{completed.stderr[-2000:]}"
    return completed


def run_express_script(script: Path) -> Any:
    """Runs a comparison script with Node.js 26 and returns the JSON it printed."""
    return json.loads(run_node_script(script).stdout)


def start_after_express_exits(settings: Settings) -> ProtectedTestDatabase:
    # The Node.js process has closed its connections, but PostgreSQL can list a closing session
    # for a few milliseconds longer, and the guard refuses while any other session is listed.
    # Each attempt runs every check again; only that one refusal is retried, briefly.
    for attempt in range(1, START_ATTEMPTS + 1):
        lifecycle = ProtectedTestDatabase(settings)
        try:
            lifecycle.start()
        except UnsafeTestDatabaseError as error:
            if not str(error).startswith("Other sessions are connected") or attempt == START_ATTEMPTS:
                raise
            time.sleep(0.2)
        else:
            return lifecycle
    raise AssertionError("unreachable")


def as_express_json(value: object) -> Any:
    """Round-trips through JSON, writing datetimes as JavaScript's Date#toJSON does."""

    def default(item: object) -> str:
        if isinstance(item, datetime):
            return to_iso_string(item)
        raise TypeError(f"not JSON serialisable: {type(item).__name__}")

    return json.loads(json.dumps(value, default=default))
