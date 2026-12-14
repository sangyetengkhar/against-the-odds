"""JSON responses: JavaScript number and date rules, envelopes, Express's ETag and req.fresh."""

import json
import math
from datetime import UTC, datetime, timedelta, timezone

import anyio
import pytest
from starlette.types import Message

from app.api.responses import (
    JSON_MEDIA_TYPE,
    JsonResponse,
    data_response,
    error_response,
    is_fresh,
    javascript_json_value,
    weak_etag,
)

# ETags taken from the Express API's responses (express 5.3.0, etag 1.8.1).
EXPRESS_ETAGS = {
    b'{"data":{"name":"Against the Odds API","docs":"/api/health"}}': 'W/"3d-hWWAIlLAvH51cXNVMlUy9iayfQo"',
    b'{"error":{"message":"Request body must be valid JSON"}}': 'W/"37-NE+ZrtZuAVnjarwkDc5aje7sxjY"',
    b'{"error":{"message":"Route not found: POST /api/provider"}}': 'W/"3b-XM56plA+4KBBjEzSlrs73C6WoQY"',
    b"": 'W/"0-2jmj7l5rSw0yVb/vlWAYkK/YBwk"',
}


def scope(method: str = "GET", **headers: str) -> dict[str, object]:
    return {
        "type": "http",
        "method": method,
        "headers": [(name.replace("_", "-").encode(), value.encode()) for name, value in headers.items()],
    }


@pytest.mark.parametrize(("body", "etag"), EXPRESS_ETAGS.items())
def test_etags_are_computed_as_express_computes_them(body: bytes, etag: str) -> None:
    assert weak_etag(body) == etag


def test_values_are_converted_as_json_stringify_writes_them() -> None:
    moment = datetime(2026, 8, 21, 15, 0, 0, 123456, tzinfo=timezone(timedelta(hours=-4)))
    value = {
        "createdAt": moment,
        "nested": [{"kickoffAt": "2026-08-21T15:00:00-04:00", "score": 1.0}],
        "negativeZero": -0.0,
        "fraction": 0.25,
        "notANumber": math.nan,
        "infinite": -math.inf,
        "tuple": (1, 2.0),
        "flags": [True, False, None],
        "count": 3,
    }

    assert javascript_json_value(value) == {
        "createdAt": "2026-08-21T19:00:00.123Z",  # UTC, milliseconds, Z (Date#toJSON)
        "nested": [{"kickoffAt": "2026-08-21T15:00:00-04:00", "score": 1}],  # PostgreSQL text unchanged
        "negativeZero": 0,
        "fraction": 0.25,
        "notANumber": None,
        "infinite": None,
        "tuple": [1, 2],
        "flags": [True, False, None],
        "count": 3,
    }


def test_the_body_is_compact_utf8_json_with_express_content_type() -> None:
    response = JsonResponse({"data": {"name": "Z" + chr(0xFC) + "rich", "value": -0.0, "list": [1.0, 2.5]}})

    assert response.body == '{"data":{"name":"Z\u00fcrich","value":0,"list":[1,2.5]}}'.encode()
    assert response.headers["content-type"] == JSON_MEDIA_TYPE == "application/json; charset=utf-8"
    assert response.headers["etag"] == weak_etag(bytes(response.body))
    assert response.headers["content-length"] == str(len(response.body))


def test_values_that_json_cannot_hold_are_errors_not_guesses() -> None:
    with pytest.raises(TypeError):
        JsonResponse({"data": object()})


def test_envelopes() -> None:
    assert json.loads(bytes(data_response([1]).body)) == {"data": [1]}
    assert json.loads(bytes(data_response([], meta={"total": 0}).body)) == {"data": [], "meta": {"total": 0}}
    assert data_response({}, status_code=201).status_code == 201
    assert json.loads(bytes(error_response(404, "Match not found").body)) == {"error": {"message": "Match not found"}}


@pytest.mark.parametrize(
    ("details", "included"),
    [({"name": "Required"}, True), ({}, True), ([], True), (None, False), ("", False), (0, False)],
)
def test_error_details_are_included_when_javascript_would_find_them_truthy(details: object, included: bool) -> None:
    body = json.loads(bytes(error_response(400, "Please fix the highlighted fields", details).body))

    assert ("details" in body["error"]) is included


ETAG = 'W/"3d-hWWAIlLAvH51cXNVMlUy9iayfQo"'
STRONG = ETAG.removeprefix("W/")


@pytest.mark.parametrize(
    ("request_scope", "status", "fresh"),
    [
        (scope(if_none_match=ETAG), 200, True),
        (scope(if_none_match=STRONG), 200, True),  # weak comparison
        (scope("HEAD", if_none_match=ETAG), 200, True),
        (scope(if_none_match=f'"other", {ETAG}'), 200, True),
        (scope(if_none_match=f"  {ETAG} ,x"), 200, True),
        (scope(if_none_match="*"), 200, True),
        (scope(if_none_match='W/"0-other"'), 200, False),
        (scope(if_none_match=""), 200, False),
        (scope(), 200, False),
        (scope(if_none_match=ETAG, cache_control="no-cache"), 200, False),
        (scope(if_none_match=ETAG, cache_control="max-age=0, no-cache"), 200, False),
        (scope(if_none_match=ETAG, cache_control="no-cache-please"), 200, True),
        (scope(if_none_match=ETAG, if_modified_since="Thu, 10 Dec 2026 19:14:22 GMT"), 200, True),  # ignored
        (scope(if_none_match="", if_modified_since="Thu, 10 Dec 2026 19:14:22 GMT"), 200, False),
        (scope(if_none_match=" *"), 200, False),  # only the exact value * matches anything
        (scope(if_modified_since="Thu, 10 Dec 2026 19:14:22 GMT"), 200, False),  # no Last-Modified is sent
        (scope("POST", if_none_match="*"), 200, False),
        (scope("PUT", if_none_match=ETAG), 200, False),
        (scope(if_none_match=ETAG), 404, False),
        (scope(if_none_match=ETAG), 503, False),
        (scope(if_none_match=ETAG), 201, True),
    ],
)
def test_freshness_follows_express(request_scope: dict[str, object], status: int, fresh: bool) -> None:
    assert is_fresh(request_scope, status, ETAG) is fresh


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_a_fresh_response_is_a_304_without_body_or_content_headers(method: str) -> None:
    sent: list[Message] = []

    async def receive() -> Message:
        raise AssertionError("not called")

    async def send(message: Message) -> None:
        sent.append(message)

    response = data_response({"name": "x"})

    async def respond() -> None:
        await response(scope(method, if_none_match=response.headers["etag"]), receive, send)

    anyio.run(respond)

    start, body = sent
    assert start["status"] == 304
    header_names = {name for name, _value in start["headers"]}
    assert b"etag" in header_names
    assert not header_names & {b"content-type", b"content-length"}
    assert body["body"] == b""


def test_timestamps_have_millisecond_precision_in_utc() -> None:
    moment = datetime(2026, 1, 2, 3, 4, 5, 999999, tzinfo=UTC)

    assert javascript_json_value(moment) == "2026-01-02T03:04:05.999Z"
