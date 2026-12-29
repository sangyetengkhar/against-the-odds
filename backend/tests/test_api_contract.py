"""The Python API against the recorded Express contract (marker `database`, shared lifecycle).

tests/api_contract/ holds:
- scenario.json: the requests (hand-written);
- expected_express.json: Express's responses, recorded by record_express.mjs before Express was
  retired (never edited by hand; see tests/EXPRESS_RECORDINGS.md);
- differences.json: the reviewed, intentional differences, each with its reason.

This test does not need Node.js or Express: it sends every scenario request to the Python
application and compares status, headers and body (key order included) with the recording after
applying differences.json. Like the recorder, it starts from freshly reset tables of the
protected test database (its own lifecycle, marker standalone_database) loaded with seed.sql,
and runs with the clock at START_MS, the instant the recorder gave Express. Responses are normalised exactly
as the recorder normalised Express's (described in tests/EXPRESS_RECORDINGS.md); the masks are
named per step in scenario.json and check the format of what they hide.
"""

import base64
import json
import re
from pathlib import Path
from typing import Any

import pytest
from api_support import START_MS, RawResponse, RecordingTransport, api_settings, load_contract_seed, raw_request
from canonical_support import entry, league_file
from express_parity import start_protected_lifecycle
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.api.responses import weak_etag
from app.api.routes import auth, matches, predictions, system
from app.canonical.import_openfootball import import_openfootball
from app.canonical.load_reference import load_reference
from app.config import Settings
from app.db.engine import Database
from app.main import create_app

pytestmark = [pytest.mark.database, pytest.mark.standalone_database]

CONTRACT_DIR = Path(__file__).parent / "api_contract"
DROPPED_HEADERS = frozenset({"date", "connection", "keep-alive"})
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
CHUNK_SIZE = 4096
SUBSTITUTION = re.compile(r"\{\{(etag|strong-etag|token):([^}]+)\}\}")


def load(name: str) -> Any:
    return json.loads((CONTRACT_DIR / name).read_text(encoding="utf-8"))


SCENARIO = load("scenario.json")["steps"]
API_ROUTERS = (system.router, auth.router, matches.router, predictions.router)
RECORDING = load("expected_express.json")
# An entry names one step ("step") or several with the same reason and change ("steps").
DIFFERENCES = {
    step_id: entry
    for entry in load("differences.json")["differences"]
    for step_id in (entry["steps"] if "steps" in entry else [entry["step"]])
}


class SwitchableDatabase(Database):
    """The protected test database, or an outage like an unreachable server (one step uses it)."""

    def __init__(self, inner: Database) -> None:
        super().__init__(inner.engine)
        self.available = True

    def connect(self) -> Any:
        if not self.available:
            raise OperationalError("SELECT 1", None, ConnectionRefusedError("synthetic outage"))
        return super().connect()


def body_bytes(body: dict[str, Any] | None) -> bytes | None:
    if body is None:
        return None
    if "text" in body:
        return str(body["text"]).encode()
    if "base64" in body:
        return base64.b64decode(str(body["base64"]))
    prefix, suffix = '{"padding":"', '"}'
    size = int(body["jsonOfSize"])
    return (prefix + "x" * (size - len(prefix) - len(suffix)) + suffix).encode()


def substitute(value: str, remembered: dict[str, str]) -> str:
    """{{etag:<step>}}, {{strong-etag:<step>}} and {{token:<step>}} from this backend's responses."""

    def replace(match: re.Match[str]) -> str:
        kind, step = match.groups()
        saved = remembered[f"{'token' if kind == 'token' else 'etag'}:{step}"]
        return saved.removeprefix("W/") if kind == "strong-etag" else saved

    return SUBSTITUTION.sub(replace, value)


def remember(step_id: str, response: RawResponse, remembered: dict[str, str]) -> None:
    if (etag := response.header("etag")) is not None:
        remembered[f"etag:{step_id}"] = etag
    try:
        token = json.loads(response.body).get("data", {}).get("token")
    except ValueError, AttributeError:
        token = None
    if isinstance(token, str):
        remembered[f"token:{step_id}"] = token


def send(client: TestClient, request: dict[str, Any], remembered: dict[str, str]) -> RawResponse:
    headers = [
        ("host", "127.0.0.1"),
        *((name, substitute(value, remembered)) for name, value in request.get("headers", [])),
    ]
    body = body_bytes(request.get("body"))
    if body is not None and request["body"].get("chunked"):
        chunks = [body[start : start + CHUNK_SIZE] for start in range(0, len(body), CHUNK_SIZE)]
        return raw_request(client, request["method"], request["target"], headers, chunks=chunks)
    return raw_request(client, request["method"], request["target"], headers, body=body)


def mask_value(value: object, format_: str, where: str) -> str:
    valid = isinstance(value, str) and ISO_DATE.match(value) if format_ == "iso-date" else type(value) is int
    assert valid, f"{where} is not a {format_}: the mask would hide a real difference"
    return f"<{format_}>"


def normalise(step: dict[str, Any], response: RawResponse) -> dict[str, Any]:
    mask = step.get("mask", {})
    masked_headers = mask.get("headers", [])
    names = sorted({name for name, _value in response.headers} - DROPPED_HEADERS)
    headers = {name: "<masked>" if name in masked_headers else response.header(name) for name in names}
    for name in masked_headers:
        assert name in headers, f"{step['id']}: masked header {name} is missing"
    record: dict[str, Any] = {"id": step["id"], "status": response.status, "headers": headers}
    text = response.body.decode()
    if "body" not in mask:
        return {**record, "body": text}
    value = json.loads(text)
    for path, format_ in mask["body"].items():
        *parents, last = [int(key) if key.isdigit() else key for key in path.split(".")]
        parent = value
        for key in parents:
            parent = parent[key]
        parent[last] = mask_value(parent[last], format_, f"{step['id']} {path}")
    return {**record, "json": value}


def expected_for_python(record: dict[str, Any]) -> dict[str, Any]:
    difference = DIFFERENCES.get(record["id"])
    if difference is None:
        return record
    python = difference["python"]
    expected = {**record, "headers": dict(record["headers"])}
    if "status" in python:
        expected["status"] = python["status"]
    if "body" in python:
        expected["body"] = python["body"]
        body = python["body"].encode()
        expected["headers"].update({"content-length": str(len(body)), "etag": weak_etag(body)})
    for name, value in python.get("headers", {}).items():
        if value is None:
            expected["headers"].pop(name, None)
        else:
            expected["headers"][name] = value
    expected["headers"] = dict(sorted(expected["headers"].items()))
    return expected


def test_the_recording_covers_the_scenario() -> None:
    assert [record["id"] for record in RECORDING["steps"]] == [step["id"] for step in SCENARIO]
    assert RECORDING["recordedWith"]["node"] == "26"


def test_every_route_is_compared_on_a_successful_request() -> None:
    """Each route of the Python API appears in the scenario with a request Express answered
    with 2xx, so no endpoint is ported without its success case being compared."""
    succeeded = [
        (step["request"]["method"], step["request"]["target"].split("?")[0])
        for step, record in zip(SCENARIO, RECORDING["steps"], strict=True)
        if 200 <= record["status"] < 300
    ]
    routes = [route for router in API_ROUTERS for route in router.routes if isinstance(route, APIRoute)]
    assert len(routes) == 14  # the 14 routes of the Express API (server/src/app.js and routes/)
    for route in routes:
        static_parts = re.split(r"\{[^}]+\}", route.path)
        pattern = re.compile("[^/]+".join(re.escape(part) for part in static_parts) + "/?", re.IGNORECASE)
        methods = set(route.methods or ())
        methods |= {"HEAD"} if "GET" in methods else set()  # Express answers HEAD with the GET route
        covered = [method for method, path in succeeded if method in methods and pattern.fullmatch(path)]
        assert covered, f"no successful contract step reaches {sorted(methods)} {route.path}"


def test_every_difference_is_documented_and_changes_the_express_record() -> None:
    records = {record["id"]: record for record in RECORDING["steps"]}
    for step_id, difference in DIFFERENCES.items():
        assert step_id in records, f"differences.json names an unknown step {step_id}"
        assert len(difference["reason"]) > 40, f"{step_id}: give the reason for the difference"
        assert expected_for_python(records[step_id]) != records[step_id], f"{step_id}: the entry changes nothing"


@pytest.mark.parametrize("schema", ["first revision", "latest", "latest with history"])
def test_python_responses_match_the_express_contract(database_settings: Settings, schema: str) -> None:
    """On the schema that production has, on the latest one, and with historical data beside the matches: no response
    may show a difference."""
    lifecycle = start_protected_lifecycle(database_settings)
    try:
        if schema == "first revision":
            lifecycle.reset_with_schema_sql()  # identical to it: test_migrations.py
        else:
            lifecycle.reset_schema()
        load_contract_seed(lifecycle.database)
        if schema == "latest with history":
            load_reference(lifecycle.database, apply=True)
            for year in (2024, 2025):
                match = entry(f"{year}-08-17", "Arsenal FC", "Chelsea FC", [2, 1])
                import_openfootball(lifecycle.database, [league_file(match, year=year)], apply=True)
        mismatches, provider_requests = run_scenario(lifecycle.database)
    finally:
        lifecycle.stop()
    assert provider_requests == [], "the API contacted the football provider"
    assert not mismatches, "\n".join(mismatches)


def run_scenario(database: Database) -> tuple[list[str], list[Any]]:
    switchable = SwitchableDatabase(database)
    transport = RecordingTransport()
    app = create_app(api_settings(), database=switchable, http_client=transport.client(), clock=lambda: START_MS)
    remembered: dict[str, str] = {}
    mismatches: list[str] = []
    with TestClient(app) as client:
        for step, record in zip(SCENARIO, RECORDING["steps"], strict=True):
            switchable.available = step.get("database") != "unavailable"
            for _attempt in range(step.get("repeat", 1)):
                response = send(client, step["request"], remembered)
            remember(step["id"], response, remembered)
            actual, expected = normalise(step, response), expected_for_python(record)
            if json.dumps(actual) != json.dumps(expected):  # key order included
                mismatches.append(
                    f"{step['id']}:\n  python:   {json.dumps(actual)}\n  expected: {json.dumps(expected)}"
                )

    return mismatches, transport.requests
