"""The Python API against the recorded Express contract (marker `database`, shared lifecycle).

tests/api_contract/ holds:
- scenario.json: the requests (hand-written);
- expected_express.json: Express's responses, recorded by record_express.mjs (never edited by
  hand; test_api_contract_recording.py checks it is current while Express exists);
- differences.json: the reviewed, intentional differences, each with its reason.

This test does not need Node.js or Express: it sends every scenario request to the Python
application, on the protected test database, and compares status, headers and body (key order
included) with the recording after applying differences.json. Responses are normalised exactly
as record_express.mjs normalises Express's (see its header comment); the masks are named per
step in scenario.json and check the format of what they hide.
"""

import base64
import json
import re
from pathlib import Path
from typing import Any

import pytest
from api_support import START_MS, RawResponse, RecordingTransport, api_settings, raw_request
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.api.responses import weak_etag
from app.db.engine import Database
from app.main import create_app

pytestmark = pytest.mark.database

CONTRACT_DIR = Path(__file__).parent / "api_contract"
DROPPED_HEADERS = frozenset({"date", "connection", "keep-alive"})
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
CHUNK_SIZE = 4096
SUBSTITUTION = re.compile(r"\{\{(etag|strong-etag|token):([^}]+)\}\}")
JWT = re.compile(r"^([A-Za-z0-9_-]+)\.([A-Za-z0-9_-]+)\.[A-Za-z0-9_-]{43}$")
RATE_LIMIT = re.compile(r"^limit=(\d+), remaining=(\d+), reset=(\d+)$")
WINDOW_SECONDS = 900


def load(name: str) -> Any:
    return json.loads((CONTRACT_DIR / name).read_text(encoding="utf-8"))


SCENARIO = load("scenario.json")["steps"]
RECORDING = load("expected_express.json")
DIFFERENCES = {entry["step"]: entry for entry in load("differences.json")["differences"]}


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


def is_login_token(value: object) -> bool:
    match = JWT.match(value) if isinstance(value, str) else None
    if match is None:
        return False

    def decode(part: str) -> Any:
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))

    header, payload = decode(match.group(1)), decode(match.group(2))
    return (
        json.dumps(header, separators=(",", ":")) == '{"alg":"HS256","typ":"JWT"}'
        and list(payload) == ["sub", "iat", "exp"]
        and re.fullmatch(r"[1-9][0-9]*", str(payload["sub"])) is not None
        and isinstance(payload["sub"], str)
        and payload["exp"] - payload["iat"] == 7 * 24 * 60 * 60
    )


def is_valid(value: object, format_: str) -> bool:
    if format_ == "iso-date":
        return isinstance(value, str) and ISO_DATE.match(value) is not None
    if format_ == "integer":
        return type(value) is int
    assert format_ == "jwt", format_
    return is_login_token(value)


def mask_value(value: object, format_: str, where: str) -> str:
    assert is_valid(value, format_), f"{where} is not a {format_}: the mask would hide a real difference"
    return f"<{format_}>"


def mask_header_value(value: str | None, format_: str, where: str) -> str:
    """Masks only the seconds of a rate limit header, after checking the rest of its format."""
    if format_ == "ratelimit":
        match = RATE_LIMIT.match(value or "")
        if match and int(match.group(3)) <= WINDOW_SECONDS:
            return f"limit={match.group(1)}, remaining={match.group(2)}, reset=<seconds>"
    elif format_ == "seconds" and re.fullmatch(r"[0-9]+", value or "") and int(value or "0") <= WINDOW_SECONDS:
        return "<seconds>"
    raise AssertionError(f"{where} is not a {format_} header: the mask would hide a real difference")


def normalise(step: dict[str, Any], response: RawResponse) -> dict[str, Any]:
    mask = step.get("mask", {})
    masked_headers = mask.get("headers", [])
    names = sorted({name for name, _value in response.headers} - DROPPED_HEADERS)
    headers = {name: "<masked>" if name in masked_headers else response.header(name) for name in names}
    for name in masked_headers:
        assert name in headers, f"{step['id']}: masked header {name} is missing"
    for name, format_ in mask.get("headerFormats", {}).items():
        headers[name] = mask_header_value(response.header(name), format_, f"{step['id']} {name}")
    record: dict[str, Any] = {"id": step["id"], "status": response.status, "headers": headers}
    text = response.body.decode()
    if "body" not in mask:
        return {**record, "body": text}
    value = json.loads(text)
    for path, format_ in mask["body"].items():
        *parents, last = path.split(".")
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


def test_every_difference_is_documented_and_changes_the_express_record() -> None:
    records = {record["id"]: record for record in RECORDING["steps"]}
    for step_id, difference in DIFFERENCES.items():
        assert step_id in records, f"differences.json names an unknown step {step_id}"
        assert len(difference["reason"]) > 40, f"{step_id}: give the reason for the difference"
        assert expected_for_python(records[step_id]) != records[step_id], f"{step_id}: the entry changes nothing"


def test_python_responses_match_the_express_contract(database: Database) -> None:
    switchable = SwitchableDatabase(database)
    transport = RecordingTransport()
    # A fixed clock: the rate limit's Retry-After is then always 900 here (Express's seconds,
    # which depend on its real clock, are masked in the recording).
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

    assert transport.requests == [], "the API contacted the football provider"
    assert not mismatches, "\n".join(mismatches)
