"""Compares the Python repositories with the unchanged Express models on the same steps.

repository_parity/scenario.json lists synthetic steps (users, matches of three providers,
predictions of two users, constraint violations, SQL-like text).
repository_parity/expected_express.json holds what the Express models returned, recorded by
express_repositories.mjs on a freshly reset against_the_odds_test (under the Express
safeguards and the shared lock). The Python test runs the same steps on a freshly reset
database through its own protected lifecycle and compares the results with the recording as
JSON, key order included: datetimes are written as Express's res.json writes Date objects
(toISOString). Times set by NOW() (createdAt, updatedAt and the last sync time) differ between
runs, so only their format is compared. The comparison needs no Node, so it keeps protecting
the behaviour after Express is retired; while Express exists, a second test checks with
Node.js 26 that the recording is current. To record it again after an approved change, from
server/ with Node 26 and never while other database tests run:

    NODE_ENV=test node ../backend/tests/repository_parity/express_repositories.mjs
"""

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from express_parity import ISO_DATE, as_express_json, run_node_script, start_after_express_exits
from sqlalchemy.exc import DBAPIError

from app.auth import repository as users
from app.config import Settings
from app.db.engine import Database
from app.db.health import database_is_available
from app.matches import repository as matches
from app.predictions import repository as predictions

pytestmark = [pytest.mark.database, pytest.mark.standalone_database]

PARITY_DIR = Path(__file__).parent / "repository_parity"
NOW_KEYS = frozenset({"createdAt", "updatedAt"})
NOW_PLACEHOLDER = "<set by NOW()>"

type Operation = Callable[..., object]


def scores(values: Mapping[str, Any]) -> dict[str, Any]:
    # Like the Express models, a score that is not given is stored as NULL.
    names = {"predictedHomeScore": "predicted_home_score", "predictedAwayScore": "predicted_away_score"}
    return {python: values[js] for js, python in names.items() if js in values}


def python_operations(database: Database) -> dict[str, Operation]:
    """The scenario's operation names (the Express function names) mapped to the Python ports."""
    return {
        "createUser": lambda user: users.create_user(
            database, name=user["name"], email=user["email"], password_hash=user["passwordHash"]
        ),
        "findUserWithHashByEmail": lambda email: users.find_user_with_hash_by_email(database, email),
        "findUserById": lambda user_id: users.find_user_by_id(database, user_id),
        "emailExists": lambda email: users.email_exists(database, email),
        "upsertMatches": lambda rows: matches.upsert_matches(database, rows),
        "findMatchesBySeason": lambda *scope: matches.find_matches_by_season(database, *scope),
        "findMatchById": lambda match_id: matches.find_match_by_id(database, match_id),
        "getLastSyncedAt": lambda *scope: matches.get_last_synced_at(database, *scope),
        "findPredictionsByUser": lambda user_id: predictions.find_predictions_by_user(database, user_id),
        "findPredictionForUserAndMatch": lambda user_id, match_id: predictions.find_prediction_for_user_and_match(
            database, user_id, match_id
        ),
        "findPredictionById": lambda prediction_id: predictions.find_prediction_by_id(database, prediction_id),
        "findPredictionWithMatch": lambda prediction_id, user_id: predictions.find_prediction_with_match(
            database, prediction_id, user_id
        ),
        "createPrediction": lambda values: predictions.create_prediction(
            database,
            user_id=values["userId"],
            match_id=values["matchId"],
            predicted_outcome=values["predictedOutcome"],
            **scores(values),
        ),
        "updatePrediction": lambda prediction_id, user_id, values: predictions.update_prediction(
            database, prediction_id, user_id, predicted_outcome=values["predictedOutcome"], **scores(values)
        ),
        "deletePrediction": lambda prediction_id, user_id: predictions.delete_prediction(
            database, prediction_id, user_id
        ),
        "health": lambda: database_is_available(database),
    }


def run_python(settings: Settings, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lifecycle = start_after_express_exits(settings)
    try:
        lifecycle.reset_schema()
        operations = python_operations(lifecycle.database)
        results: list[dict[str, Any]] = []
        for step in steps:
            try:
                results.append({"op": step["op"], "result": operations[step["op"]](*step["args"])})
            except DBAPIError as error:  # PostgreSQL errors are expected results, as in the script
                results.append({"op": step["op"], "error": error.orig.sqlstate})  # type: ignore[union-attr]
        return results
    finally:
        lifecycle.stop()


def mask_now(value: object, *, key: str | None = None) -> object:
    if isinstance(value, dict):
        return {name: mask_now(item, key=name) for name, item in value.items()}
    if isinstance(value, list):
        return [mask_now(item, key=key) for item in value]
    if key in NOW_KEYS:
        assert isinstance(value, str), (key, value)
        assert ISO_DATE.match(value), (key, value)
        return NOW_PLACEHOLDER
    return value


def normalise(results: list[dict[str, Any]]) -> list[object]:
    normalised: list[object] = []
    for step in as_express_json(results):
        if step["op"] == "getLastSyncedAt" and step.get("result") is not None:
            assert ISO_DATE.match(step["result"]), step
            step = {**step, "result": NOW_PLACEHOLDER}
        normalised.append(mask_now(step))
    return normalised


def test_the_python_repositories_return_what_the_express_models_returned(database_settings: Settings) -> None:
    steps = json.loads((PARITY_DIR / "scenario.json").read_text())["steps"]

    express = json.loads((PARITY_DIR / "expected_express.json").read_text())["steps"]
    python = normalise(run_python(database_settings, steps))

    assert len(express) == len(python) == len(steps)
    for index, (expected, actual) in enumerate(zip(express, python, strict=True)):
        # Dumped without sorting, so key order counts too.
        assert json.dumps(actual) == json.dumps(expected), f"step {index}: {steps[index]['op']}"

    # The comparison is only useful if the scenario reaches every operation and every error.
    operations = {step["op"] for step in steps}
    assert operations == set(python_operations(Database.__new__(Database)))
    errors = {step["error"] for step in express if isinstance(step, dict) and "error" in step}
    assert errors == {"23502", "23503", "23505", "23514"}


def test_the_express_recording_is_current(database_settings: Settings) -> None:
    run_node_script(PARITY_DIR / "express_repositories.mjs", "--check")
    # The script has released the shared lock and closed its sessions (every guard check runs).
    start_after_express_exits(database_settings).stop()
