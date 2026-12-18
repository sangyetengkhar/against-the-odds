"""Compares the Python football service with the unchanged Express service on the same steps.

football_parity/scenario.json lists synthetic steps: provider replies (fictional clubs, HTTP
errors, malformed data, rate limits, a broken batch), service calls, and changes to the cache
age. football_parity/expected_express.json holds what the Express service returned, recorded
by express_football.mjs (fetch replaced, the shared lock, a freshly reset
against_the_odds_test). The Python test runs the same steps on a freshly reset database
through its own protected lifecycle, with httpx2.MockTransport and synthetic settings
(synchronization enabled for this test only), and compares the results with the recording.

Results are compared as JSON, key order included. Times set by NOW() or by the clock (the last
sync time, createdAt, updatedAt) differ between runs, so only their format is compared.
"Configure" starts a new Python service, as Express's _resetStateForTests clears its state.
The comparison needs no Node, so it outlives Express; while Express exists, a second test
checks with Node.js 26 that the recording is current. To record it again after an approved
change, from server/ with Node 26 and never while other database tests run:

    NODE_ENV=test node ../backend/tests/football_parity/express_football.mjs
"""

import json
from pathlib import Path
from typing import Any

import httpx2
import pytest
from express_parity import ISO_DATE, as_express_json, run_node_script, start_after_express_exits
from football_support import BASE_URL, TOKEN, football_settings
from sqlalchemy import text

from app.config import Settings
from app.db.engine import Database
from app.errors import AppError
from app.football.http import create_http_client
from app.football.service import DatabaseMatchRepository, FootballService

pytestmark = [pytest.mark.database, pytest.mark.standalone_database]

PARITY_DIR = Path(__file__).parent / "football_parity"
TIME_KEYS = frozenset({"lastSyncedAt", "createdAt", "updatedAt"})
TIME_PLACEHOLDER = "<set by the clock>"


class ScriptedProvider:
    """The mocked football-data.org: answers each request with the next scripted reply."""

    def __init__(self) -> None:
        self.replies: list[dict[str, Any]] = []
        self.requests: list[dict[str, object]] = []
        self.token = TOKEN
        self.unexpected = 0

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append({"url": str(request.url), "token": request.headers.get("X-Auth-Token") == self.token})
        if not self.replies:
            self.unexpected += 1
            raise httpx2.ConnectError("no reply was scripted")
        reply = self.replies.pop(0)
        if reply.get("network"):
            raise httpx2.ConnectError("fetch failed")
        content = reply["raw"].encode() if "raw" in reply else json.dumps(reply.get("body")).encode()
        headers = {"Content-Type": "application/json", **reply.get("headers", {})}
        return httpx2.Response(reply.get("status", 200), content=content, headers=headers)


class PythonRun:
    def __init__(self, database: Database) -> None:
        self.database = database
        self.provider = ScriptedProvider()
        self.client = create_http_client(httpx2.MockTransport(self.provider))
        self.service = self.configure({})
        self.season: list[Any] = []

    def configure(self, settings: dict[str, Any]) -> FootballService:
        token = settings.get("token", TOKEN)
        self.provider.replies.clear()
        self.provider.requests.clear()
        self.provider.token = token
        # A new service (and provider and limiter): Express's _resetStateForTests.
        self.service = FootballService(
            football_settings(
                football_provider=settings.get("provider", "football-data"),
                football_data_org_token=token,
                football_data_org_requests_per_minute=settings.get("requestsPerMinute", 1000),
                football_data_org_base_url=BASE_URL,
            ),
            DatabaseMatchRepository(self.database),
            client=self.client,
        )
        return self.service

    def execute(self, sql: str) -> None:
        with self.database.transaction() as connection:
            connection.execute(text(sql))

    def step(self, step: dict[str, Any]) -> dict[str, Any]:
        op = step["op"]
        if op == "configure":
            self.configure(step["settings"])
        elif op == "reply":
            self.provider.replies.extend(step["replies"])
        elif op == "makeStale":
            self.execute("UPDATE matches SET updated_at = NOW() - INTERVAL '2 hours'")
        elif op == "deleteMatches":
            self.execute("DELETE FROM matches")
        elif op == "requests":
            result = list(self.provider.requests)
            self.provider.requests.clear()
            return {"op": op, "result": result}
        elif op == "getSeasonMatches":
            return {"op": op, **self.season_matches(step.get("project"))}
        elif op == "getHeadToHead":
            found = next(m for m in self.season if m["externalMatchId"] == step["target"])
            target = {**found, **step["override"]}
            return {"op": op, **outcome(lambda: self.service.get_head_to_head(target, self.season))}
        elif op == "getProviderInfo":
            return {"op": op, "result": self.service.get_provider_info()}
        elif op == "getProviderStatus":
            return {"op": op, "result": self.service.get_provider_status()}
        else:
            raise AssertionError(f"unknown step {op}")
        return {"op": op}

    def season_matches(self, keys: list[str] | None) -> dict[str, Any]:
        result = outcome(self.service.get_season_matches)
        if "result" in result:
            self.season = result["result"]["matches"]
            if keys is not None:
                projected = [{key: match[key] for key in keys} for match in self.season]
                result = {"result": {**result["result"], "matches": projected}}
        return result


def outcome(work: Any) -> dict[str, Any]:
    try:
        return {"result": work()}
    except AppError as error:
        return {"error": {"status": error.status_code, "message": error.message}}


def run_python(settings: Settings, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lifecycle = start_after_express_exits(settings)
    try:
        lifecycle.reset_schema()
        run = PythonRun(lifecycle.database)
        try:
            results = [run.step(step) for step in steps]
        finally:
            run.client.close()
        assert run.provider.unexpected == 0, "the Python service sent unexpected requests"
        return results
    finally:
        lifecycle.stop()


def mask_times(value: object, *, key: str | None = None) -> object:
    if isinstance(value, dict):
        return {name: mask_times(item, key=name) for name, item in value.items()}
    if isinstance(value, list):
        return [mask_times(item, key=key) for item in value]
    if key in TIME_KEYS and value is not None:
        assert isinstance(value, str), (key, value)
        assert ISO_DATE.match(value), (key, value)
        return TIME_PLACEHOLDER
    return value


def normalise(results: list[dict[str, Any]]) -> list[object]:
    return [mask_times(step) for step in as_express_json(results)]


@pytest.fixture
def steps() -> list[dict[str, Any]]:
    loaded: list[dict[str, Any]] = json.loads((PARITY_DIR / "scenario.json").read_text())["steps"]
    return loaded


def test_the_python_football_service_returns_what_the_express_service_returned(
    database_settings: Settings, steps: list[dict[str, Any]]
) -> None:
    express = json.loads((PARITY_DIR / "expected_express.json").read_text())["steps"]
    python = normalise(run_python(database_settings, steps))

    assert len(express) == len(python) == len(steps)
    for index, (expected, actual) in enumerate(zip(express, python, strict=True)):
        # Dumped without sorting, so key order counts too.
        assert json.dumps(actual) == json.dumps(expected), f"step {index}: {steps[index]['op']}"

    # The comparison is only useful if the scenario reaches the behaviour it is meant to cover.
    text_of_results = json.dumps(express)
    for expected_text in (
        '"source": "live"',
        '"source": "cache"',
        '"source": "season"',
        '"source": "unavailable"',
        '"source": "fixtures"',
        '"stale": true',
        "rate limit reached. Please try again in a minute",
        "request limit reached (1 per minute)",
        "could not be reached",
        "unreadable response (HTTP 502)",
        "returned season 2025 when 2026 was requested",
        "returned competition 2014",
        "violates not-null constraint",
        "FOOTBALL_DATA_ORG_TOKEN is missing",
        "No fixtures were found for season 2026.",
        '"status": "PEN"',
        '"status": "AET"',
    ):
        assert expected_text in text_of_results, expected_text
    assert TOKEN not in text_of_results


def test_the_express_recording_is_current(database_settings: Settings) -> None:
    run_node_script(PARITY_DIR / "express_football.mjs", "--check")
    # The script has released the shared lock and closed its sessions (every guard check runs).
    start_after_express_exits(database_settings).stop()
