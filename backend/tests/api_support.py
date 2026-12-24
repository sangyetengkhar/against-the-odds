"""Test doubles and helpers for the HTTP API tests (no database, no network).

- `api_settings()`: synthetic settings (APP_ENV=test, a fake football-data.org token, a
  synthetic JWT secret, two allowed browser origins). Never reads backend/.env.
- `FakeDatabase`: stands in for app.db.engine.Database; counts connections and can fail.
- `RecordingTransport`: an httpx2 mock transport that records every request. The API tests
  expect it to stay empty: nothing in Stage 4A may contact a football provider.
- `raw_request()`: sends one request straight to the ASGI application, with the exact target,
  headers and body framing given (TestClient rewrites targets such as //api/provider and
  always adds a Content-Length).
"""

import urllib.parse
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio
import httpx2
from fastapi import FastAPI
from fastapi.testclient import TestClient
from football_support import BASE_URL, TOKEN
from sqlalchemy.exc import OperationalError
from starlette.types import ASGIApp, Message

from app.config import Settings
from app.db.engine import Database
from app.football.http import create_http_client
from app.main import create_app

CONTRACT_SEED = Path(__file__).parent / "api_contract" / "seed.sql"

ALLOWED_ORIGIN = "http://localhost:5173"
OTHER_ALLOWED_ORIGIN = "https://app.example.test"
DISALLOWED_ORIGIN = "https://not-allowed.example.test"
START_MS = 1_796_000_000_123  # 2026-11-30T00:53:20.123Z
# The secret the Express recordings were made with (tests/EXPRESS_RECORDINGS.md) and the cross-language
# JWT tests, so tokens from either backend verify in the other. Never a real secret.
JWT_SECRET = "synthetic-jwt-secret-for-contract-tests-only"  # noqa: S105 - synthetic

# Synthetic sensitive values: tests check that none of them appears in a response or a log.
SENTINEL_PASSWORD = "Sentinel-Password-5f1e2d"  # noqa: S105 - synthetic
SENTINEL_HASH = "$2b$12$SentinelHashSentinelHashSentinelHashSentinelHashSent"
SENTINEL_JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJzZW50aW5lbCJ9.c2VudGluZWwtc2lnbmF0dXJl"
SENTINEL_EMAIL = "sentinel.person@example.test"
SENTINELS = (SENTINEL_PASSWORD, SENTINEL_HASH, SENTINEL_JWT, SENTINEL_EMAIL, TOKEN)


def api_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_env": "test",
        "football_data_org_token": TOKEN,
        "football_data_org_base_url": BASE_URL,
        "client_origin": f"{ALLOWED_ORIGIN}, {OTHER_ALLOWED_ORIGIN}",
        "jwt_secret": JWT_SECRET,
        **overrides,
    }
    return Settings(_env_file=None, **values)


def load_contract_seed(database: Database) -> None:
    """Inserts the synthetic matches of api_contract/seed.sql (a database test's own tables only)."""
    with database.transaction() as connection:
        connection.execution_options(no_parameters=True).exec_driver_sql(CONTRACT_SEED.read_text(encoding="utf-8"))


class _FakeConnection:
    def execute(self, _statement: object) -> None:
        return None


class FakeDatabase(Database):
    """Answers SELECT 1, or fails like an unreachable database when `available` is False."""

    def __init__(self, *, available: bool = True, failure: Exception | None = None) -> None:
        self.available = available
        self.failure = failure  # raised by connect() instead of the usual database error
        self.connects = 0
        self.disposed = 0
        self.dispose_error: Exception | None = None

    @contextmanager
    def connect(self) -> Iterator[Any]:
        self.connects += 1
        if self.failure is not None:
            raise self.failure
        if not self.available:
            raise OperationalError("SELECT 1", None, ConnectionRefusedError("synthetic outage"))
        yield _FakeConnection()

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        with self.connect() as connection:
            yield connection

    def dispose(self) -> None:
        self.disposed += 1
        if self.dispose_error is not None:
            raise self.dispose_error


@dataclass
class RecordingTransport:
    requests: list[httpx2.Request] = field(default_factory=list)

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return httpx2.Response(599, json={"message": "no request was expected"})

    def client(self) -> httpx2.Client:
        return create_http_client(httpx2.MockTransport(self))


@dataclass
class ApiHarness:
    app: FastAPI
    database: FakeDatabase
    transport: RecordingTransport
    http_client: httpx2.Client


def build_app(
    settings: Settings | None = None,
    *,
    database: FakeDatabase | None = None,
    clock_ms: float = START_MS,
    uptime_seconds: Sequence[float] = (100.0, 112.4),
) -> ApiHarness:
    """An application with fake resources, a fixed clock and a scripted monotonic clock."""
    database = database or FakeDatabase()
    transport = RecordingTransport()
    readings = iter([*uptime_seconds])
    last = [uptime_seconds[-1]]

    def monotonic() -> float:
        last[0] = next(readings, last[0])
        return last[0]

    http_client = transport.client()
    app = create_app(
        settings or api_settings(),
        database=database,
        http_client=http_client,
        clock=lambda: clock_ms,
        monotonic=monotonic,
    )
    return ApiHarness(app, database, transport, http_client)


@dataclass(frozen=True)
class RawResponse:
    status: int
    headers: list[tuple[str, str]]
    body: bytes

    def header(self, name: str) -> str | None:
        values = [value for key, value in self.headers if key == name.lower()]
        return ", ".join(values) if values else None

    def header_names(self) -> set[str]:
        return {key for key, _value in self.headers}


async def call_asgi(
    app: ASGIApp,
    method: str,
    target: str,
    headers: Sequence[tuple[str, str]] = (),
    body: bytes | None = None,
    chunks: Sequence[bytes] | None = None,
    peer: tuple[str, int] = ("127.0.0.1", 50000),
) -> RawResponse:
    """One HTTP request through the ASGI interface, built as Uvicorn builds it.

    `peer` is the connection's address (scope["client"]), which the login rate limit counts.
    """
    raw_path, _, query = target.partition("?")
    header_list = [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in headers]
    names = {name for name, _value in header_list}
    messages: list[dict[str, Any]]
    if chunks is not None:
        if b"transfer-encoding" not in names:
            header_list.append((b"transfer-encoding", b"chunked"))
        messages = [{"type": "http.request", "body": chunk, "more_body": True} for chunk in chunks]
        messages.append({"type": "http.request", "body": b"", "more_body": False})
    else:
        if body is not None and b"content-length" not in names:
            header_list.append((b"content-length", str(len(body)).encode()))
        messages = [{"type": "http.request", "body": body or b"", "more_body": False}]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": urllib.parse.unquote(raw_path),
        "raw_path": raw_path.encode("ascii"),
        "query_string": query.encode("ascii"),
        "root_path": "",
        "headers": header_list,
        "client": peer,
        "server": ("testserver", 80),
        "state": {},
    }
    finished = anyio.Event()

    async def receive() -> Message:
        if messages:
            return messages.pop(0)
        await finished.wait()
        return {"type": "http.disconnect"}

    status = 0
    response_headers: list[tuple[str, str]] = []
    parts: list[bytes] = []

    async def send(message: Message) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
            response_headers.extend((k.decode("latin-1").lower(), v.decode("latin-1")) for k, v in message["headers"])
        elif message["type"] == "http.response.body":
            parts.append(message.get("body", b""))

    await app(scope, receive, send)
    finished.set()
    return RawResponse(status, response_headers, b"".join(parts))


def raw_request(
    client: TestClient,
    method: str,
    target: str,
    headers: Sequence[tuple[str, str]] = (),
    body: bytes | None = None,
    chunks: Sequence[bytes] | None = None,
    peer: tuple[str, int] = ("127.0.0.1", 50000),
) -> RawResponse:
    """call_asgi on the event loop of a started TestClient (whose lifespan has run)."""
    portal = client.portal
    assert portal is not None, "use the TestClient as a context manager"
    response: RawResponse = portal.call(call_asgi, client.app, method, target, headers, body, chunks, peer)
    return response
