"""HTTP behaviour shared by every route: routing, CORS, security headers, bodies and errors.

In-process ASGI tests with fake resources: no database, no network. Expected values come from
the Express API (server/src/app.js and its middleware), except where the module docstrings of
app.api record a deliberate difference.
"""

import asyncio
import gzip
import json
import logging
from collections.abc import Iterator

import psycopg
import pytest
from api_support import (
    ALLOWED_ORIGIN,
    DISALLOWED_ORIGIN,
    OTHER_ALLOWED_ORIGIN,
    SENTINEL_EMAIL,
    SENTINEL_HASH,
    SENTINEL_JWT,
    SENTINEL_PASSWORD,
    SENTINELS,
    ApiHarness,
    build_app,
    raw_request,
)
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError, OperationalError
from starlette.responses import StreamingResponse

from app.api import body as body_module
from app.api.body import JSON_BODY_LIMIT_BYTES
from app.api.middleware import SECURITY_HEADERS, ErrorGuardMiddleware
from app.api.request_values import json_body
from app.api.responses import JsonResponse, data_response
from app.api.routing import ExpressRoutingMiddleware, _Template
from app.errors import AppError
from app.test_database_guard import UnsafeTestDatabaseError

JSON = ("content-type", "application/json")


@pytest.fixture
def harness() -> ApiHarness:
    harness = build_app()
    app = harness.app

    # Test-only routes, added before the first request (the middleware stack is built lazily).
    @app.post("/test/echo")
    def echo(request: Request) -> JsonResponse:
        value = json_body(request)
        return data_response({"body": value, "parsed": value is not None})

    @app.get("/test/app-error")
    def app_error() -> JsonResponse:
        raise AppError(409, "You already have a prediction for this match. Edit it instead", {"matchId": "taken"})

    @app.get("/test/unavailable")
    def unavailable() -> JsonResponse:
        raise AppError(503, "football-data.org could not be reached")

    @app.get("/test/crash")
    def crash() -> JsonResponse:
        raise ValueError(f"leaked {SENTINEL_PASSWORD} {SENTINEL_HASH}")

    @app.get("/test/bad-details")
    def bad_details() -> JsonResponse:
        raise AppError(400, "Please fix the highlighted fields", {"field": object()})

    @app.get("/test/database/{sqlstate}")
    def database_error(sqlstate: str) -> JsonResponse:
        raise synthetic_database_error(sqlstate)

    @app.get("/test/operational")
    def operational() -> JsonResponse:
        raise OperationalError(f"SELECT {SENTINEL_HASH}", {"password": SENTINEL_PASSWORD}, OSError(SENTINEL_PASSWORD))

    @app.get("/test/unsafe-test-database")
    def unsafe() -> JsonResponse:
        raise UnsafeTestDatabaseError("The shared test database lock was lost")

    @app.get("/test/stream")
    def stream() -> StreamingResponse:
        def chunks() -> Iterator[bytes]:
            yield b'{"data":'
            raise RuntimeError(SENTINEL_PASSWORD)

        return StreamingResponse(chunks(), media_type="application/json")

    @app.get("/test/typed")
    def typed(number: int) -> JsonResponse:
        return data_response(number)

    return harness


@pytest.fixture
def client(harness: ApiHarness) -> Iterator[TestClient]:
    with TestClient(harness.app) as client:
        yield client


def synthetic_database_error(sqlstate: str) -> IntegrityError:
    """A psycopg error as SQLAlchemy raises it, with sensitive values in its text and parameters."""
    error_class = psycopg.errors.lookup(sqlstate)
    driver_error = error_class(f"duplicate key value\nDETAIL:  Key (email)=({SENTINEL_EMAIL}) {SENTINEL_HASH}")
    return IntegrityError("INSERT INTO users ...", {"password_hash": SENTINEL_HASH}, driver_error)


def assert_no_sentinels(*texts: str) -> None:
    for text in texts:
        for sentinel in SENTINELS:
            assert sentinel not in text


def assert_security_headers(headers: dict[str, str] | list[tuple[str, str]]) -> None:
    present = dict(headers) if isinstance(headers, list) else headers
    for name, value in SECURITY_HEADERS:
        assert present.get(name) == value, name
    assert "x-powered-by" not in present
    assert "server" not in present


# ---- Express's three Stage 4A API tests (server/tests/api.test.js) ----


def test_unknown_routes_return_404_json(client: TestClient) -> None:
    response = client.get("/api/nope")

    assert response.status_code == 404
    assert response.json()["error"]["message"]


def test_malformed_json_returns_400(client: TestClient) -> None:
    response = client.post("/api/auth/login", content=b"{oops", headers=dict([JSON]))

    assert response.status_code == 400


# (The third, "GET /api/health reports database ok", needs PostgreSQL: test_api_database.py.)

# ---- Routing ----


@pytest.mark.parametrize("path", ["/api/provider", "/API/PROVIDER", "/Api/Provider/", "/api/provider/"])
def test_static_paths_match_case_insensitively_with_an_optional_trailing_slash(client: TestClient, path: str) -> None:
    response = client.get(path, follow_redirects=False)

    assert response.status_code == 200
    assert response.json()["data"]["id"] == "football-data"


@pytest.mark.parametrize("target", ["/api/provider//", "//api/provider", "/api//provider", "/api/provider.json"])
def test_other_spellings_are_not_routes(client: TestClient, target: str) -> None:
    response = raw_request(client, "GET", target)

    assert response.status == 404
    assert json.loads(response.body) == {"error": {"message": f"Route not found: GET {target}"}}


def test_path_parameters_keep_the_clients_text_when_the_static_parts_are_normalised() -> None:
    template = _Template("/api/matches/{match_id}/analysis")

    assert template.canonical("/API/Matches/AbC%20d/ANALYSIS/") == "/api/matches/AbC%20d/analysis"
    assert template.canonical("/api/matches/1/analysis") == "/api/matches/1/analysis"
    assert template.canonical("/api/matches//analysis") is None
    assert template.canonical("/api/matches/1/2/analysis") is None


def test_only_the_path_is_rewritten_query_and_raw_path_are_kept() -> None:
    seen: list[dict[str, object]] = []

    async def inner(scope: dict[str, object], _receive: object, _send: object) -> None:
        seen.append(scope)

    middleware = ExpressRoutingMiddleware(inner, paths=["/api/matches/{match_id}"])  # type: ignore[arg-type]
    request = {
        "type": "http",
        "method": "HEAD",
        "path": "/API/Matches/AbC/",
        "raw_path": b"/API/Matches/AbC/",
        "query_string": b"status=Upcoming&team=a%20b",
        "headers": [],
    }
    asyncio.run(middleware(request, None, None))  # type: ignore[arg-type]

    assert seen[0]["path"] == "/api/matches/AbC"
    assert seen[0]["method"] == "GET"
    assert seen[0]["ato.original_method"] == "HEAD"
    assert seen[0]["raw_path"] == b"/API/Matches/AbC/"
    assert seen[0]["query_string"] == b"status=Upcoming&team=a%20b"
    assert request["path"] == "/API/Matches/AbC/"  # the caller's scope is not changed


def test_head_returns_the_get_headers_without_a_body(client: TestClient) -> None:
    get = raw_request(client, "GET", "/api/provider")
    head = raw_request(client, "HEAD", "/API/provider/")

    assert head.status == 200
    assert head.body == b""
    assert head.header("content-length") == get.header("content-length") == str(len(get.body))
    assert head.header("etag") == get.header("etag")
    assert head.header("content-type") == "application/json; charset=utf-8"


def test_head_of_an_unknown_route_is_a_404_without_a_body(client: TestClient) -> None:
    response = raw_request(client, "HEAD", "/api/nope")

    assert response.status == 404
    assert response.body == b""
    assert response.header("content-length") == str(len(b'{"error":{"message":"Route not found: HEAD /api/nope"}}'))


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "PROPFIND"])
def test_unsupported_methods_are_unknown_routes_not_405(client: TestClient, method: str) -> None:
    response = raw_request(client, method, "/api/health")

    assert response.status == 404
    assert "allow" not in response.header_names()
    assert json.loads(response.body) == {"error": {"message": f"Route not found: {method} /api/health"}}


def test_the_not_found_message_leaves_out_the_query_string(client: TestClient) -> None:
    # Express repeats req.originalUrl, query string included; the query string can hold values
    # a client did not mean to have repeated (a documented difference).
    response = client.get(f"/api/nope?token={SENTINEL_JWT}&x=1")

    assert response.json() == {"error": {"message": "Route not found: GET /api/nope"}}


@pytest.mark.parametrize("target", ["/api/he%ZZalth", "/api/nope/%E0%A4%A", "/api/%2e%2e/provider", "/api/n%C3%A9"])
def test_malformed_or_unusual_percent_encoding_is_an_unknown_route_quoted_as_sent(
    client: TestClient, target: str
) -> None:
    response = raw_request(client, "GET", target)

    assert response.status == 404
    assert json.loads(response.body) == {"error": {"message": f"Route not found: GET {target}"}}


def test_no_route_redirects(client: TestClient) -> None:
    for path in ("/api/provider/", "/API/HEALTH/", "/api/", "/api"):
        assert client.get(path, follow_redirects=False).status_code in (200, 404)


# ---- Security headers ----


def test_security_headers_are_sent_on_every_kind_of_response(client: TestClient) -> None:
    responses = [
        raw_request(client, "GET", "/"),
        raw_request(client, "GET", "/api/nope"),
        raw_request(client, "POST", "/api/nope", [JSON], b"{oops"),
        raw_request(client, "GET", "/test/crash"),
        raw_request(client, "GET", "/test/app-error"),
        raw_request(client, "OPTIONS", "/api/auth/login", [("origin", ALLOWED_ORIGIN)]),
        raw_request(client, "OPTIONS", "/api/auth/login", [("origin", DISALLOWED_ORIGIN)]),
        raw_request(client, "HEAD", "/api/health"),
    ]
    etag = raw_request(client, "GET", "/").header("etag") or ""
    responses.append(raw_request(client, "GET", "/", [("if-none-match", etag)]))

    assert [response.status for response in responses] == [200, 404, 400, 500, 409, 204, 404, 200, 304]
    for response in responses:
        assert_security_headers(response.headers)


# ---- CORS ----


def test_an_allowed_origin_is_named_in_the_response(client: TestClient) -> None:
    for origin in (ALLOWED_ORIGIN, OTHER_ALLOWED_ORIGIN):
        response = raw_request(client, "GET", "/api/provider", [("origin", origin)])

        assert response.header("access-control-allow-origin") == origin
        assert response.header("vary") == "Origin"
        assert "access-control-allow-credentials" not in response.header_names()


def test_a_request_without_an_origin_gets_only_vary(client: TestClient) -> None:
    for headers in ([], [("origin", "")]):
        response = raw_request(client, "GET", "/api/provider", headers)

        assert response.header("vary") == "Origin"
        assert "access-control-allow-origin" not in response.header_names()


def test_a_disallowed_origin_gets_no_cors_headers_but_the_request_still_runs(client: TestClient) -> None:
    response = raw_request(client, "GET", "/api/provider", [("origin", DISALLOWED_ORIGIN)])

    assert response.status == 200
    assert not {name for name in response.header_names() if name.startswith("access-control-") or name == "vary"}


@pytest.mark.parametrize("path", ["/api/auth/login", "/api/nope", "/api/predictions/1"])
def test_preflight_from_an_allowed_origin_is_answered_on_any_path(client: TestClient, path: str) -> None:
    response = raw_request(
        client,
        "OPTIONS",
        path,
        [("origin", ALLOWED_ORIGIN), ("access-control-request-method", "PUT"), ("access-control-request-headers", "x")],
    )

    assert response.status == 204
    assert response.body == b""
    assert response.header("access-control-allow-origin") == ALLOWED_ORIGIN
    assert response.header("access-control-allow-methods") == "GET,POST,PUT,DELETE"
    assert response.header("access-control-allow-headers") == "Content-Type,Authorization"
    assert response.header("vary") == "Origin"
    assert response.header("content-length") == "0"
    assert not response.header_names() & {"content-type", "etag", "access-control-max-age"}


def test_preflight_without_an_origin_is_answered_without_allow_origin(client: TestClient) -> None:
    response = raw_request(client, "OPTIONS", "/api/provider")

    assert response.status == 204
    assert "access-control-allow-origin" not in response.header_names()
    assert response.header("access-control-allow-methods") == "GET,POST,PUT,DELETE"


def test_preflight_from_a_disallowed_origin_reaches_the_routes(client: TestClient) -> None:
    response = raw_request(
        client, "OPTIONS", "/api/auth/login", [("origin", DISALLOWED_ORIGIN), ("access-control-request-method", "POST")]
    )

    assert response.status == 404
    assert json.loads(response.body) == {"error": {"message": "Route not found: OPTIONS /api/auth/login"}}
    assert not {name for name in response.header_names() if name.startswith("access-control-")}


# ---- ETag and conditional requests ----


def test_a_matching_if_none_match_gives_304(client: TestClient) -> None:
    first = client.get("/api/provider")
    second = client.get("/api/provider", headers={"if-none-match": first.headers["etag"]})

    assert second.status_code == 304
    assert second.content == b""
    assert second.headers["etag"] == first.headers["etag"]
    assert "content-type" not in second.headers
    assert second.headers["vary"] == "Origin"


def test_conditional_requests_never_turn_errors_or_writes_into_304(client: TestClient) -> None:
    assert client.get("/api/nope", headers={"if-none-match": "*"}).status_code == 404
    assert client.get("/test/app-error", headers={"if-none-match": "*"}).status_code == 409
    assert client.post("/test/echo", json={}, headers={"if-none-match": "*"}).status_code == 200


# ---- Request bodies ----


def json_of_size(size: int) -> bytes:
    prefix, suffix = b'{"padding":"', b'"}'
    return prefix + b"x" * (size - len(prefix) - len(suffix)) + suffix


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b'{"a":1}', {"a": 1}),
        (b"[1,2]", [1, 2]),
        (b"", {}),
        (b' \r\n\t{"a":true}', {"a": True}),
        (chr(0xFEFF).encode() + b'{"bom":1}', {"bom": 1}),
        (b'{"name":"a\xffb"}', {"name": "a" + chr(0xFFFD) + "b"}),
        (b'{"a":1,"a":2}', {"a": 2}),
    ],
)
def test_json_bodies_are_parsed_before_the_route_runs(client: TestClient, body: bytes, expected: object) -> None:
    response = client.post("/test/echo", content=body, headers=dict([JSON]))

    assert response.status_code == 200
    assert response.json() == {"data": {"body": expected, "parsed": True}}


INVALID_JSON_BODIES = [b"{oops", b'"text"', b"42", b"null", b"true", b"   ", b'{"a":NaN}', b"[Infinity]", b'{"a":1}x']


@pytest.mark.parametrize("body", [*INVALID_JSON_BODIES, b"[" * 20000])
def test_invalid_json_is_400_before_routing(client: TestClient, body: bytes) -> None:
    for path in ("/test/echo", "/api/nope", "/api/health"):
        response = client.post(path, content=body, headers=dict([JSON]))

        assert response.status_code == 400
        assert response.json() == {"error": {"message": "Request body must be valid JSON"}}


@pytest.mark.parametrize(
    "content_type", ["text/plain", "application/x-www-form-urlencoded", "application/json-patch+json", "json"]
)
def test_other_content_types_are_not_parsed(client: TestClient, content_type: str) -> None:
    response = client.post("/test/echo", content=b"{oops", headers={"content-type": content_type})

    assert response.json() == {"data": {"body": None, "parsed": False}}


@pytest.mark.parametrize(
    "content_type",
    ["application/json", "APPLICATION/JSON", "application/json; charset=utf-8", 'application/json;charset="UTF-8"'],
)
def test_json_media_type_and_utf8_charset_are_matched_as_express_matches_them(
    client: TestClient, content_type: str
) -> None:
    response = client.post("/test/echo", content=b'{"a":1}', headers={"content-type": content_type})

    assert response.json()["data"]["parsed"] is True


@pytest.mark.parametrize(("charset", "shown"), [("latin1", "LATIN1"), ("utf-16", "UTF-16"), ("utf8", "UTF8")])
def test_other_charsets_are_415(client: TestClient, charset: str, shown: str) -> None:
    response = client.post("/api/nope", content=b"{}", headers={"content-type": f"application/json; charset={charset}"})

    assert response.status_code == 415
    assert response.json() == {"error": {"message": f'unsupported charset "{shown}"'}}


@pytest.mark.parametrize("encoding", ["gzip", "deflate", "br", "GZIP"])
def test_compressed_bodies_are_415(client: TestClient, encoding: str) -> None:
    response = client.post(
        "/test/echo", content=gzip.compress(b"{}"), headers={**dict([JSON]), "content-encoding": encoding}
    )

    assert response.status_code == 415
    assert response.json() == {"error": {"message": f'unsupported content encoding "{encoding.lower()}"'}}


def test_identity_encoding_is_accepted(client: TestClient) -> None:
    response = client.post("/test/echo", content=b"{}", headers={**dict([JSON]), "content-encoding": "identity"})

    assert response.json()["data"]["parsed"] is True


def test_the_body_limit_is_20480_bytes(client: TestClient) -> None:
    assert JSON_BODY_LIMIT_BYTES == 20480
    at_limit = client.post("/test/echo", content=json_of_size(20480), headers=dict([JSON]))
    over_limit = client.post("/test/echo", content=json_of_size(20481), headers=dict([JSON]))

    assert at_limit.status_code == 200
    assert over_limit.status_code == 413
    assert over_limit.json() == {"error": {"message": "request entity too large"}}


def test_the_limit_applies_without_a_content_length(client: TestClient) -> None:
    def chunks(body: bytes) -> list[bytes]:
        return [body[index : index + 4096] for index in range(0, len(body), 4096)]

    at_limit = raw_request(client, "POST", "/test/echo", [JSON], chunks=chunks(json_of_size(20480)))
    over_limit = raw_request(client, "POST", "/test/echo", [JSON], chunks=chunks(json_of_size(20481)))

    assert at_limit.status == 200
    assert over_limit.status == 413


def test_a_declared_length_over_the_limit_is_refused_without_reading(client: TestClient) -> None:
    response = raw_request(client, "POST", "/test/echo", [JSON, ("content-length", "999999")], body=b"{}")

    assert response.status == 413


def test_reading_stops_as_soon_as_the_limit_is_passed() -> None:
    received: list[int] = []
    chunk = b"x" * 8192

    async def receive() -> dict[str, object]:
        received.append(1)
        return {"type": "http.request", "body": chunk, "more_body": True}  # never ends

    scope = {"type": "http", "headers": [(b"transfer-encoding", b"chunked")]}
    with pytest.raises(body_module.BodyError):
        asyncio.run(body_module.read_body(scope, receive))
    assert len(received) == 3  # 24576 bytes > 20480: refused at the third chunk


def test_a_body_is_not_read_without_a_length_or_transfer_encoding(client: TestClient) -> None:
    response = raw_request(client, "POST", "/test/echo", [JSON])

    assert response.status == 200
    assert json.loads(response.body) == {"data": {"body": None, "parsed": False}}


def test_errors_never_repeat_the_body(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    body = f'{{"password":"{SENTINEL_PASSWORD}", oops'.encode()
    response = client.post("/api/auth/login", content=body, headers={**dict([JSON]), "authorization": SENTINEL_JWT})

    assert response.status_code == 400
    assert_no_sentinels(response.text, caplog.text)


# ---- Errors ----


def test_app_errors_use_the_error_envelope_with_details(client: TestClient) -> None:
    response = client.get("/test/app-error")

    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "message": "You already have a prediction for this match. Edit it instead",
            "details": {"matchId": "taken"},
        }
    }
    assert "retry-after" not in response.headers


def test_server_side_app_errors_are_logged_with_their_message_only(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    response = client.get("/test/unavailable")

    assert response.status_code == 503
    assert response.json() == {"error": {"message": "football-data.org could not be reached"}}
    expected = "[api] GET /test/unavailable failed: AppError 503: football-data.org could not be reached"
    assert caplog.messages == [expected]


@pytest.mark.parametrize(
    ("sqlstate", "status", "message"),
    [
        ("23505", 409, "That record already exists"),
        ("23503", 400, "The request breaks a data rule"),
        ("23514", 400, "The request breaks a data rule"),
    ],
)
def test_constraint_violations_are_mapped_as_express_maps_them(
    client: TestClient, caplog: pytest.LogCaptureFixture, sqlstate: str, status: int, message: str
) -> None:
    response = client.get(f"/test/database/{sqlstate}")

    assert response.status_code == status
    assert response.json() == {"error": {"message": message}}
    assert caplog.messages == []  # Express does not log them either
    assert_no_sentinels(response.text)


def test_other_database_errors_are_a_generic_500_with_a_safe_log_line(
    client: TestClient, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    not_null = client.get("/test/database/23502")
    operational = client.get("/test/operational")

    for response in (not_null, operational):
        assert response.status_code == 500
        assert response.json() == {"error": {"message": "Something went wrong on our side"}}
    assert caplog.messages == [
        "[api] GET /test/database/23502 failed: IntegrityError (NotNullViolation) sqlstate=23502 constraint=None",
        "[api] GET /test/operational failed: OperationalError (OSError) sqlstate=None constraint=None",
    ]
    captured = capfd.readouterr()
    assert_no_sentinels(not_null.text, operational.text, caplog.text, captured.out, captured.err)


def test_unexpected_exceptions_are_a_generic_500_and_are_not_re_raised(
    client: TestClient, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    # TestClient re-raises whatever reaches Starlette's ServerErrorMiddleware, so a normal
    # response here also proves that Uvicorn would have nothing to log.
    response = client.get("/test/crash", headers={"authorization": f"Bearer {SENTINEL_JWT}"})

    assert response.status_code == 500
    assert response.json() == {"error": {"message": "Something went wrong on our side"}}
    assert caplog.messages == ["[api] GET /test/crash failed: ValueError"]
    assert all(record.exc_info is None for record in caplog.records)
    captured = capfd.readouterr()
    assert_no_sentinels(response.text, caplog.text, captured.out, captured.err)


def test_an_error_inside_an_exception_handler_is_caught_by_the_guard(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    response = client.get("/test/bad-details")

    assert response.status_code == 500
    assert caplog.messages == ["[api] GET /test/bad-details failed: TypeError"]


def test_an_error_inside_the_middleware_is_caught_by_the_guard(
    client: TestClient, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_raw: bytes) -> object:
        raise RuntimeError(SENTINEL_PASSWORD)

    monkeypatch.setattr(body_module, "parse_json_body", broken)
    response = client.post("/api/nope", content=b"{}", headers=dict([JSON]))

    assert response.status_code == 500
    assert response.json() == {"error": {"message": "Something went wrong on our side"}}
    assert caplog.messages == ["[api] POST /api/nope failed: RuntimeError"]
    assert_security_headers(dict(response.headers))


def test_an_error_after_the_response_started_is_logged_without_a_second_response(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    response = client.get("/test/stream")

    assert response.status_code == 200  # already sent before the failure
    assert caplog.messages == ["[api] GET /test/stream failed: RuntimeError"]
    assert_no_sentinels(response.text, caplog.text)


def test_test_database_safety_failures_are_answered_and_then_re_raised(harness: ApiHarness) -> None:
    with TestClient(harness.app) as client, pytest.raises(UnsafeTestDatabaseError):
        client.get("/test/unsafe-test-database")

    with TestClient(harness.app, raise_server_exceptions=False) as quiet:
        assert quiet.get("/test/unsafe-test-database").status_code == 500


def test_fastapi_validation_errors_are_400_without_the_input(client: TestClient) -> None:
    response = client.get(f"/test/typed?number={SENTINEL_PASSWORD}")

    assert response.status_code == 400
    assert response.json() == {"error": {"message": "The request is not valid"}}


@pytest.mark.parametrize("exception", [asyncio.CancelledError(), KeyboardInterrupt(), SystemExit(1)])
def test_cancellation_and_exit_pass_through_the_guard(
    exception: BaseException, caplog: pytest.LogCaptureFixture
) -> None:
    async def app(_scope: object, _receive: object, _send: object) -> None:
        raise exception

    guard = ErrorGuardMiddleware(app)

    async def receive() -> dict[str, object]:
        return {"type": "http.disconnect"}

    async def send(_message: object) -> None:
        raise AssertionError("nothing may be sent")

    with pytest.raises(type(exception)):
        asyncio.run(guard({"type": "http", "method": "GET", "path": "/", "headers": []}, receive, send))
    assert caplog.messages == []


def test_logs_from_the_api_go_to_the_app_api_logger(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR, logger="app.api"):
        client.get("/test/crash")

    assert [record.name for record in caplog.records] == ["app.api"]
