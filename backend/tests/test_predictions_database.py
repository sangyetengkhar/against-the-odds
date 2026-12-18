"""The prediction endpoints against the protected test database (marker `database`).

Ports the eleven prediction tests of server/tests/api.test.js and adds what the contract
scenario cannot show: the lock as time passes, LOCK_STARTED_MATCHES=false, accounts deleted
while their token is still valid, simultaneous creates, ownership in SQL, conditional requests
across users, Cache-Control, log safety and connections returned. The synthetic matches come
from tests/api_contract/seed.sql; ids are looked up by external id because the tables are
emptied, not recreated, before each test. Users are inserted directly with a placeholder hash
(no bcrypt) and given tokens signed with the synthetic secret, except where registration is
part of the Express test being ported.
"""

import logging
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import pytest
from api_support import JWT_SECRET, START_MS, RecordingTransport, api_settings, load_contract_seed
from fastapi.testclient import TestClient
from football_support import join_all, run_in_threads
from httpx2 import Response
from sqlalchemy import text

from app.auth.repository import create_user
from app.auth.tokens import TokenService
from app.db.engine import Database
from app.main import create_app

pytestmark = pytest.mark.database

FINISHED = 700001  # FT
CANCELLED = 700008  # CANC
LIVE = 700009  # 2H, kicked off before the fixed clock
UPCOMING = 700010  # NS, 2026-12-05T15:00:00Z
LATER = 700013  # NS, 2026-12-06T16:00:00Z
KICKS_OFF_NOW = 680001  # NS, kick-off exactly at START_MS
KICKS_OFF_NEXT_MS = 680002  # NS, kick-off one millisecond after START_MS
UPCOMING_KICKOFF_MS = 1_796_482_800_000  # 2026-12-05T15:00:00Z

PLACEHOLDER_HASH = "$2b$04$" + "x" * 53  # never checked: these users never log in
LOCKED = "Predictions are locked once a match has kicked off"
DUPLICATE = "You already have a prediction for this match. Edit it instead"


def checked_out(database: Database) -> int:
    pool: Any = database.engine.pool
    return int(pool.checkedout())


class Api:
    """A client for one app, with a clock the test can move and helpers for users and matches."""

    def __init__(self, client: TestClient, database: Database, clock: list[float]) -> None:
        self.client = client
        self.database = database
        self.clock = clock
        self._tokens = TokenService(JWT_SECRET, "7d", clock=lambda: clock[0])

    def user(self, name: str) -> tuple[int, dict[str, str]]:
        created = create_user(
            self.database, name=name, email=f"{name.lower()}@example.test", password_hash=PLACEHOLDER_HASH
        )
        return created["id"], {"Authorization": f"Bearer {self._tokens.sign(created['id'])}"}

    def match(self, external_id: int) -> int:
        with self.database.connect() as connection:
            query = text("SELECT id FROM matches WHERE external_match_id = :id AND provider = 'football-data'")
            return int(connection.execute(query, {"id": external_id}).scalar_one())

    def create(self, auth: dict[str, str], external_id: int, outcome: str = "DRAW", **scores: int) -> Response:
        body = {"matchId": self.match(external_id), "predictedOutcome": outcome}
        body |= {f"predicted{side.title()}Score": value for side, value in scores.items()}
        return self.client.post("/api/predictions", json=body, headers=auth)

    def rows(self) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            query = text("SELECT id, user_id, match_id, predicted_outcome FROM predictions ORDER BY id")
            return [dict(row) for row in connection.execute(query).mappings()]


def open_api(database: Database, **settings: Any) -> Iterator[Api]:
    with database.transaction() as connection:
        connection.execute(text("DELETE FROM predictions"))
        connection.execute(text("DELETE FROM matches"))
        connection.execute(text("DELETE FROM users"))
    load_contract_seed(database)
    clock = [float(START_MS)]
    transport = RecordingTransport()
    app = create_app(
        api_settings(**settings), database=database, http_client=transport.client(), clock=lambda: clock[0]
    )
    with TestClient(app) as client:
        yield Api(client, database, clock)
    assert checked_out(database) == 0, "a request kept a connection"
    assert transport.requests == [], "the API contacted the football provider"


@pytest.fixture
def api(database: Database) -> Iterator[Api]:
    yield from open_api(database)


@pytest.fixture
def unlocked_api(database: Database) -> Iterator[Api]:
    yield from open_api(database, lock_started_matches="false")


# ---- Ports of the Express tests ----


def test_the_list_starts_empty(api: Api) -> None:
    _alice, auth = api.user("Alice")
    response = api.client.get("/api/predictions", headers=auth)
    assert (response.status_code, response.json()) == (200, {"data": []})


def test_create_validates_the_outcome_and_the_score(api: Api) -> None:
    _alice, auth = api.user("Alice")
    assert api.create(auth, UPCOMING, "WIN").status_code == 400
    response = api.create(auth, UPCOMING, "HOME", home=0, away=2)
    assert response.status_code == 400
    assert response.json()["error"]["details"]["predictedScore"] == "The score does not match the outcome you picked"
    assert api.rows() == []


def test_create_returns_201_with_the_match_and_its_location(api: Api) -> None:
    alice, auth = api.user("Alice")
    response = api.create(auth, UPCOMING, "HOME", home=2, away=1)
    assert response.status_code == 201
    data = response.json()["data"]
    assert response.headers["location"] == f"/api/predictions/{data['id']}"
    assert list(data) == [
        "id",
        "predictedOutcome",
        "predictedHomeScore",
        "predictedAwayScore",
        "createdAt",
        "updatedAt",
        "match",
    ]
    assert (data["predictedOutcome"], data["predictedHomeScore"], data["predictedAwayScore"]) == ("HOME", 2, 1)
    assert data["match"]["id"] == api.match(UPCOMING)
    # The nested match is PostgreSQL's json_build_object text, returned unchanged (with its offset).
    kickoff = data["match"]["kickoffAt"]
    assert isinstance(kickoff, str)
    assert not kickoff.endswith("Z")
    assert datetime.fromisoformat(kickoff).timestamp() * 1000 == UPCOMING_KICKOFF_MS
    assert api.rows() == [
        {"id": data["id"], "user_id": alice, "match_id": api.match(UPCOMING), "predicted_outcome": "HOME"}
    ]


def test_a_second_prediction_for_the_same_match_is_409(api: Api) -> None:
    _alice, auth = api.user("Alice")
    assert api.create(auth, UPCOMING, "HOME").status_code == 201
    response = api.create(auth, UPCOMING, "DRAW")
    assert (response.status_code, response.json()["error"]["message"]) == (409, DUPLICATE)
    assert len(api.rows()) == 1


@pytest.mark.parametrize("external_id", [FINISHED, CANCELLED, LIVE, KICKS_OFF_NOW])
def test_a_match_that_kicked_off_or_is_no_longer_scheduled_is_409(api: Api, external_id: int) -> None:
    _alice, auth = api.user("Alice")
    response = api.create(auth, external_id)
    assert (response.status_code, response.json()["error"]["message"]) == (409, LOCKED)
    assert api.rows() == []


def test_a_match_one_millisecond_before_kick_off_is_open(api: Api) -> None:
    _alice, auth = api.user("Alice")
    assert api.create(auth, KICKS_OFF_NEXT_MS).status_code == 201


def test_an_unknown_match_is_404(api: Api) -> None:
    _alice, auth = api.user("Alice")
    response = api.client.post("/api/predictions", json={"matchId": 999999, "predictedOutcome": "DRAW"}, headers=auth)
    assert (response.status_code, response.json()["error"]["message"]) == (404, "Match not found")


def test_the_list_and_the_match_id_filter(api: Api) -> None:
    _alice, auth = api.user("Alice")
    created = api.create(auth, UPCOMING).json()["data"]
    later = api.create(auth, LATER).json()["data"]
    listing = api.client.get("/api/predictions", headers=auth).json()["data"]
    assert [item["id"] for item in listing] == [later["id"], created["id"]]  # latest kick-off first
    one = api.client.get(f"/api/predictions?matchId={api.match(UPCOMING)}", headers=auth).json()["data"]
    assert [item["id"] for item in one] == [created["id"]]
    too_large = api.client.get("/api/predictions?matchId=2147483648", headers=auth)
    # Approved difference: Express lets PostgreSQL refuse the id and answers 500.
    assert (too_large.status_code, too_large.json()) == (
        400,
        {"error": {"message": "matchId must be a positive whole number"}},
    )


def test_an_update_changes_it_and_clears_the_score_when_omitted(api: Api) -> None:
    _alice, auth = api.user("Alice")
    created = api.create(auth, UPCOMING, "HOME", home=2, away=1).json()["data"]
    response = api.client.put(f"/api/predictions/{created['id']}", json={"predictedOutcome": "DRAW"}, headers=auth)
    assert response.status_code == 200
    data = response.json()["data"]
    assert (data["predictedOutcome"], data["predictedHomeScore"], data["predictedAwayScore"]) == ("DRAW", None, None)
    assert data["createdAt"] == created["createdAt"]


def test_another_user_cannot_see_edit_or_delete_it(api: Api) -> None:
    _alice, alice = api.user("Alice")
    _bob, bob = api.user("Bob")
    created = api.create(alice, UPCOMING, "HOME").json()["data"]
    assert api.client.get("/api/predictions", headers=bob).json() == {"data": []}
    by_match = api.client.get(f"/api/predictions?matchId={api.match(UPCOMING)}", headers=bob)
    assert by_match.json() == {"data": []}
    target = f"/api/predictions/{created['id']}"
    for response in (
        api.client.put(target, json={"predictedOutcome": "AWAY"}, headers=bob),
        api.client.delete(target, headers=bob),
    ):
        assert (response.status_code, response.json()) == (
            403,
            {"error": {"message": "You can only manage your own predictions"}},
        )
    assert [row["predicted_outcome"] for row in api.rows()] == ["HOME"]


def test_put_and_delete_on_a_missing_prediction_are_404(api: Api) -> None:
    _alice, auth = api.user("Alice")
    put = api.client.put("/api/predictions/999999", json={"predictedOutcome": "AWAY"}, headers=auth)
    delete = api.client.delete("/api/predictions/999999", headers=auth)
    for response in (put, delete):
        assert (response.status_code, response.json()["error"]["message"]) == (404, "Prediction not found")


def test_delete_removes_it_from_the_database(api: Api) -> None:
    _alice, auth = api.user("Alice")
    created = api.create(auth, UPCOMING).json()["data"]
    response = api.client.delete(f"/api/predictions/{created['id']}", headers=auth)
    assert (response.status_code, response.content) == (204, b"")
    assert api.rows() == []


def test_registered_users_manage_their_predictions(api: Api) -> None:
    """The Express tests' own flow: a token from registration, not a signed one."""
    registered = api.client.post(
        "/api/auth/register", json={"name": "Alice Tester", "email": "alice@example.com", "password": "secret123"}
    )
    auth = {"Authorization": f"Bearer {registered.json()['data']['token']}"}
    created = api.create(auth, UPCOMING, "AWAY", home=0, away=1)
    assert created.status_code == 201
    assert api.client.get("/api/predictions", headers=auth).json()["data"][0]["id"] == created.json()["data"]["id"]


# ---- The lock over time and LOCK_STARTED_MATCHES ----


def test_an_update_is_refused_from_kick_off_but_a_delete_is_not(api: Api) -> None:
    _alice, auth = api.user("Alice")
    created = api.create(auth, UPCOMING, "HOME").json()["data"]
    target = f"/api/predictions/{created['id']}"
    api.clock[0] = UPCOMING_KICKOFF_MS - 1
    assert api.client.put(target, json={"predictedOutcome": "DRAW"}, headers=auth).status_code == 200
    api.clock[0] = UPCOMING_KICKOFF_MS
    locked = api.client.put(target, json={"predictedOutcome": "AWAY"}, headers=auth)
    assert (locked.status_code, locked.json()["error"]["message"]) == (409, LOCKED)
    assert [row["predicted_outcome"] for row in api.rows()] == ["DRAW"]
    assert api.client.delete(target, headers=auth).status_code == 204  # Express does not lock deletes


def test_an_update_of_a_match_that_has_finished_is_refused(api: Api) -> None:
    _alice, auth = api.user("Alice")
    created = api.create(auth, UPCOMING).json()["data"]
    with api.database.transaction() as connection:
        connection.execute(text("UPDATE matches SET status = 'FT' WHERE id = :id"), {"id": api.match(UPCOMING)})
    response = api.client.put(f"/api/predictions/{created['id']}", json={"predictedOutcome": "HOME"}, headers=auth)
    assert response.status_code == 409


def test_without_the_lock_any_match_can_be_predicted(unlocked_api: Api) -> None:
    _alice, auth = unlocked_api.user("Alice")
    created = unlocked_api.create(auth, FINISHED, "HOME", home=1, away=0)
    assert created.status_code == 201
    target = f"/api/predictions/{created.json()['data']['id']}"
    assert unlocked_api.client.put(target, json={"predictedOutcome": "DRAW"}, headers=auth).status_code == 200


# ---- Accounts, constraints and simultaneous requests ----


def test_a_deleted_account_lists_nothing_and_cannot_create(api: Api, caplog: pytest.LogCaptureFixture) -> None:
    alice, auth = api.user("Alice")
    with api.database.transaction() as connection:
        connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": alice})
    caplog.set_level(logging.DEBUG, logger="app")  # the application's loggers, not the test client's
    assert api.client.get("/api/predictions", headers=auth).json() == {"data": []}
    # The token is still valid (tokens are stateless, as in Express); the foreign key refuses it.
    response = api.create(auth, UPCOMING)
    assert (response.status_code, response.json()) == (400, {"error": {"message": "The request breaks a data rule"}})
    assert caplog.records == []  # a constraint answer is not logged, as in Express


def test_simultaneous_creates_for_one_match_give_one_prediction(api: Api, caplog: pytest.LogCaptureFixture) -> None:
    _alice, auth = api.user("Alice")
    match_id = api.match(UPCOMING)
    caplog.set_level(logging.DEBUG, logger="app")

    def create() -> Response:
        return api.client.post("/api/predictions", json={"matchId": match_id, "predictedOutcome": "DRAW"}, headers=auth)

    threads, results = run_in_threads(6, create)
    join_all(threads)
    statuses = sorted(result.status_code for result in results)  # type: ignore[union-attr]
    assert statuses == [201, 409, 409, 409, 409, 409]
    messages = {result.json()["error"]["message"] for result in results if result.status_code == 409}  # type: ignore[union-attr]
    # Those that saw the first insert get the controller's message; those that raced it reach the
    # unique constraint (23505), answered as Express's error handler answers it.
    assert messages <= {DUPLICATE, "That record already exists"}
    assert len(api.rows()) == 1
    assert caplog.records == []


def test_simultaneous_creates_by_different_users_all_succeed(api: Api) -> None:
    users = [api.user(name) for name in ("Ann", "Ben", "Cat", "Dan")]
    match_id = api.match(UPCOMING)
    pending = iter(users)

    def create() -> Response:
        _user_id, auth = next(pending)
        return api.client.post("/api/predictions", json={"matchId": match_id, "predictedOutcome": "AWAY"}, headers=auth)

    threads, results = run_in_threads(4, create)
    join_all(threads)
    assert [result.status_code for result in results] == [201] * 4  # type: ignore[union-attr]
    assert sorted(row["user_id"] for row in api.rows()) == sorted(user_id for user_id, _auth in users)


# ---- Authentication first, caching and log safety ----


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/predictions"),
        ("POST", "/api/predictions"),
        ("PUT", "/api/predictions/abc"),
        ("DELETE", "/api/predictions/0"),
        ("GET", "/api/predictions/1"),
        ("PATCH", "/API/Predictions/"),
        ("POST", "/api/predictions/1/extra"),
    ],
)
def test_every_path_under_the_mount_needs_a_token_first(api: Api, method: str, path: str) -> None:
    _alice, auth = api.user("Alice")
    anonymous = api.client.request(method, path, json={})
    assert (anonymous.status_code, anonymous.json()) == (401, {"error": {"message": "Please log in to continue"}})
    assert "cache-control" not in anonymous.headers
    authenticated = api.client.request(method, path, json={}, headers=auth)
    assert authenticated.status_code in (200, 400, 404)
    assert authenticated.headers["cache-control"] == "private, no-cache"


def test_authenticated_responses_are_private_whatever_their_status(api: Api) -> None:
    _alice, auth = api.user("Alice")
    created = api.create(auth, UPCOMING)
    target = f"/api/predictions/{created.json()['data']['id']}"
    responses = [
        created,
        api.client.get("/api/predictions", headers=auth),
        api.create(auth, UPCOMING),  # 409
        api.create(auth, UPCOMING, "WIN"),  # 400
        api.client.put("/api/predictions/999999", json={"predictedOutcome": "DRAW"}, headers=auth),  # 404
        api.client.delete(target, headers=auth),  # 204
    ]
    assert [response.status_code for response in responses] == [201, 200, 409, 400, 404, 204]
    assert {response.headers["cache-control"] for response in responses} == {"private, no-cache"}


def test_conditional_requests_never_skip_authentication_or_cross_users(api: Api) -> None:
    _alice, alice = api.user("Alice")
    _bob, bob = api.user("Bob")
    api.create(alice, UPCOMING)
    api.create(bob, LATER)
    etag = api.client.get("/api/predictions", headers=alice).headers["etag"]

    assert api.client.get("/api/predictions", headers={"If-None-Match": etag}).status_code == 401
    not_modified = api.client.get("/api/predictions", headers={**alice, "If-None-Match": etag})
    assert (not_modified.status_code, not_modified.content) == (304, b"")
    assert not_modified.headers["cache-control"] == "private, no-cache"
    # Bob's list is different, so Alice's ETag does not match it: Bob gets his own list.
    other = api.client.get("/api/predictions", headers={**bob, "If-None-Match": etag})
    assert other.status_code == 200
    assert [item["match"]["id"] for item in other.json()["data"]] == [api.match(LATER)]


def test_nothing_identifying_is_logged(api: Api, caplog: pytest.LogCaptureFixture) -> None:
    alice, auth = api.user("Alice")
    token = auth["Authorization"].removeprefix("Bearer ")
    caplog.set_level(logging.DEBUG)
    api.create(auth, UPCOMING)
    api.create(auth, UPCOMING)  # 409
    api.client.get("/api/predictions?matchId=abc", headers=auth)  # 400
    api.client.get("/api/predictions", headers={"Authorization": "Bearer not.a.token"})  # 401
    with api.database.transaction() as connection:
        connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": alice})
    api.create(auth, LATER)  # 23503 -> 400
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for secret in (token, "alice@example.test", "Key (", "DETAIL", "not.a.token"):
        assert secret not in logged
