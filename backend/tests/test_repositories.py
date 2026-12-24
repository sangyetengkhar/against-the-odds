"""The users, matches and predictions repositories against the real test database.

These use the shared protected lifecycle (the `database` fixture). Each test starts from
empty tables (synthetic rows are deleted, only in against_the_odds_test) and creates its own
synthetic records, so no test depends on ids or rows from another.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.auth import repository as users
from app.db.engine import Database
from app.db.health import database_is_available
from app.matches import repository as matches
from app.predictions import repository as predictions

pytestmark = pytest.mark.database

KICKOFF = "2026-08-21T19:00:00Z"
KICKOFF_UTC = datetime(2026, 8, 21, 19, 0, tzinfo=UTC)
SCOPE = ("football-data", 2021, 2026)
# Synthetic stand-ins for bcrypt hashes (no real password or hash is used).
HASH = "synthetic-hash"
SQL_LIKE_HASH = "'; --"
MARKED_HASH = "secret-hash-value"
NOT_AN_OUTCOME: Any = "WIN"  # bypasses the type hint, as a request body could


@pytest.fixture(autouse=True)
def empty_tables(database: Database) -> Iterator[None]:
    with database.transaction() as connection:
        connection.execute(text("DELETE FROM predictions"))
        connection.execute(text("DELETE FROM matches"))
        connection.execute(text("DELETE FROM users"))
    yield
    assert checked_out(database) == 0, "a repository function kept a connection"


def checked_out(database: Database) -> int:
    pool: Any = database.engine.pool
    return int(pool.checkedout())


def sqlstate(error: pytest.ExceptionInfo[DBAPIError]) -> str:
    return str(error.value.orig.sqlstate)  # type: ignore[union-attr]


def synthetic_match(external_id: int, **changes: object) -> dict[str, object]:
    match: dict[str, object] = {
        "provider": "football-data",
        "externalMatchId": external_id,
        "leagueId": 2021,
        "season": 2026,
        "competition": "Synthetic League",
        "competitionLogo": None,
        "round": "Matchday 1",
        "venue": None,
        "homeTeamId": 11,
        "homeTeam": "Northbridge FC",
        "homeTeamLogo": None,
        "awayTeamId": 12,
        "awayTeam": "Ashford Rovers",
        "awayTeamLogo": None,
        "kickoffAt": KICKOFF,
        "status": "NS",
        "homeScore": None,
        "awayScore": None,
    }
    return {**match, **changes}


def add_match(database: Database, external_id: int, **changes: object) -> int:
    matches.upsert_matches(database, [synthetic_match(external_id, **changes)])
    with database.connect() as connection:
        return int(
            connection.execute(
                text("SELECT id FROM matches WHERE provider = :provider AND external_match_id = :external_id"),
                {"provider": changes.get("provider", "football-data"), "external_id": external_id},
            ).scalar_one()
        )


def add_user(database: Database, name: str = "Synthetic Alice", email: str = "alice@example.invalid") -> int:
    return users.create_user(database, name=name, email=email, password_hash=HASH)["id"]


# ---- Users ----


def test_create_user_returns_only_the_public_columns_in_express_order(database: Database) -> None:
    user = users.create_user(
        database, name="Synthetic Alice", email="Alice.Synthetic@Example.Invalid", password_hash=HASH
    )
    assert list(user) == ["id", "name", "email", "createdAt"]
    assert isinstance(user["id"], int)
    assert user["email"] == "Alice.Synthetic@Example.Invalid"  # stored as given
    assert user["createdAt"].tzinfo is not None


def test_emails_match_case_insensitively(database: Database) -> None:
    user_id = add_user(database, email="Alice.Synthetic@Example.Invalid")
    assert users.email_exists(database, "alice.synthetic@example.invalid")
    assert users.email_exists(database, "ALICE.SYNTHETIC@EXAMPLE.INVALID")
    assert not users.email_exists(database, "bob.synthetic@example.invalid")
    found = users.find_user_with_hash_by_email(database, "ALICE.synthetic@example.INVALID")
    assert found is not None
    assert found["id"] == user_id


def test_only_the_login_lookup_returns_the_password_hash(database: Database) -> None:
    user_id = add_user(database)
    with_hash = users.find_user_with_hash_by_email(database, "alice@example.invalid")
    assert with_hash is not None
    assert list(with_hash) == ["id", "name", "email", "createdAt", "passwordHash"]
    assert with_hash["passwordHash"] == HASH
    by_id = users.find_user_by_id(database, user_id)
    assert by_id is not None
    assert "passwordHash" not in by_id
    assert list(by_id) == ["id", "name", "email", "createdAt"]


def test_a_duplicate_email_in_another_case_is_refused_with_23505(database: Database) -> None:
    add_user(database, email="alice@example.invalid")
    with pytest.raises(IntegrityError) as caught:
        users.create_user(database, name="Second Alice", email="ALICE@example.invalid", password_hash=HASH)
    assert sqlstate(caught) == "23505"
    assert caught.value.orig.diag.constraint_name == "users_email_lower_key"  # type: ignore[union-attr]
    with database.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM users")).scalar_one() == 1


def test_a_name_that_is_too_short_is_refused_with_23514(database: Database) -> None:
    with pytest.raises(IntegrityError) as caught:
        users.create_user(database, name=" X ", email="short@example.invalid", password_hash=HASH)
    assert sqlstate(caught) == "23514"


def test_missing_users_are_none_and_unknown_emails_do_not_exist(database: Database) -> None:
    assert users.find_user_by_id(database, 999_999) is None
    assert users.find_user_with_hash_by_email(database, "nobody@example.invalid") is None
    assert users.email_exists(database, "nobody@example.invalid") is False


def test_sql_like_input_is_stored_and_matched_as_ordinary_text(database: Database) -> None:
    add_user(database)
    assert users.email_exists(database, "' OR '1'='1") is False
    assert users.find_user_with_hash_by_email(database, "x' OR 1=1 --") is None
    tricky = users.create_user(
        database, name="Robert'); DROP TABLE users;--", email="o'brien@example.invalid", password_hash=SQL_LIKE_HASH
    )
    assert tricky["name"] == "Robert'); DROP TABLE users;--"
    found = users.find_user_with_hash_by_email(database, "O'BRIEN@example.invalid")
    assert found is not None
    assert found["passwordHash"] == SQL_LIKE_HASH
    with database.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM users")).scalar_one() == 2


# ---- Matches ----


def test_upsert_inserts_matches_and_returns_the_number_given(database: Database) -> None:
    assert matches.upsert_matches(database, [synthetic_match(1), synthetic_match(2, kickoffAt=KICKOFF_UTC)]) == 2
    stored = matches.find_matches_by_season(database, *SCOPE)
    assert [match["externalMatchId"] for match in stored] == [1, 2]
    assert list(stored[0]) == [
        "id", "provider", "externalMatchId", "leagueId", "season", "competition", "competitionLogo", "round",
        "venue", "homeTeamId", "homeTeam", "homeTeamLogo", "awayTeamId", "awayTeam", "awayTeamLogo", "kickoffAt",
        "status", "homeScore", "awayScore", "updatedAt",
    ]  # fmt: skip
    assert stored[0]["kickoffAt"] == stored[1]["kickoffAt"] == KICKOFF_UTC  # an ISO string or a datetime
    assert stored[0]["kickoffAt"].tzinfo is not None
    assert stored[0]["homeScore"] is None


def test_an_empty_upsert_returns_zero(database: Database) -> None:
    assert matches.upsert_matches(database, []) == 0


def test_a_conflict_updates_the_match_but_keeps_its_league_season_and_team_ids(database: Database) -> None:
    match_id = add_match(database, 1)
    before = matches.find_match_by_id(database, match_id)
    assert before is not None
    changed = synthetic_match(
        1, leagueId=2022, season=2030, homeTeamId=91, awayTeamId=92, homeTeam="Northbridge", competition="Renamed",
        venue="Synthetic Ground", kickoffAt="2026-08-21T20:30:00+01:00", status="FT", homeScore=1, awayScore=2,
    )  # fmt: skip
    assert matches.upsert_matches(database, [changed]) == 1

    after = matches.find_match_by_id(database, match_id)
    assert after is not None
    assert (after["leagueId"], after["season"], after["homeTeamId"], after["awayTeamId"]) == (2021, 2026, 11, 12)
    assert (after["homeTeam"], after["competition"], after["venue"]) == ("Northbridge", "Renamed", "Synthetic Ground")
    assert after["kickoffAt"] == datetime(2026, 8, 21, 19, 30, tzinfo=UTC)
    assert (after["status"], after["homeScore"], after["awayScore"]) == ("FT", 1, 2)
    assert after["updatedAt"] >= before["updatedAt"]


def test_one_invalid_match_rolls_back_the_whole_batch(database: Database) -> None:
    add_match(database, 1)
    batch = [
        synthetic_match(1, status="FT", homeScore=3, awayScore=0),  # a valid update
        synthetic_match(2),  # a valid insert
        synthetic_match(3, homeTeamId=14, awayTeamId=14),  # breaks CHECK (home_team_id <> away_team_id)
    ]
    with pytest.raises(IntegrityError) as caught:
        matches.upsert_matches(database, batch)
    assert sqlstate(caught) == "23514"
    stored = matches.find_matches_by_season(database, *SCOPE)
    assert [(match["externalMatchId"], match["status"]) for match in stored] == [(1, "NS")]


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"competition": None}, "23502"),  # a required field missing, as JavaScript's undefined
        ({"provider": "unknown-provider"}, "23514"),
        ({"homeScore": -1, "awayScore": 0}, "23514"),
    ],
)
def test_invalid_matches_are_refused_with_their_error_code(
    database: Database, changes: dict[str, object], code: str
) -> None:
    match = synthetic_match(1, **changes)
    if changes.get("competition", "") is None:
        del match["competition"]
    with pytest.raises(IntegrityError) as caught:
        matches.upsert_matches(database, [match])
    assert sqlstate(caught) == code


def test_seasons_are_isolated_by_provider_league_and_season(database: Database) -> None:
    football_data = add_match(database, 5001)
    old_provider = add_match(database, 5001, provider="api-football", leagueId=39, competition="Old Provider")
    add_match(database, 4001, season=2025)
    add_match(database, 6001, leagueId=2022)

    assert [match["id"] for match in matches.find_matches_by_season(database, *SCOPE)] == [football_data]
    assert [match["id"] for match in matches.find_matches_by_season(database, "api-football", 39, 2026)] == [
        old_provider
    ]
    assert matches.find_matches_by_season(database, "fixtures", 9999, 2026) == []

    # Updating the football-data match leaves the api-football row with the same external id alone.
    matches.upsert_matches(database, [synthetic_match(5001, competition="Changed")])
    untouched = matches.find_match_by_id(database, old_provider)
    assert untouched is not None
    assert untouched["competition"] == "Old Provider"


def test_matches_are_ordered_by_kickoff_then_id(database: Database) -> None:
    late = add_match(database, 1, kickoffAt="2026-08-28T19:00:00Z")
    first_tie = add_match(database, 2)
    second_tie = add_match(database, 3)
    early = add_match(database, 4, kickoffAt="2026-08-14T19:00:00Z")
    assert [match["id"] for match in matches.find_matches_by_season(database, *SCOPE)] == [
        early, first_tie, second_tie, late
    ]  # fmt: skip


def test_missing_matches_are_none(database: Database) -> None:
    assert matches.find_match_by_id(database, 999_999) is None


def test_the_last_sync_time_is_the_latest_update_in_the_scope(database: Database) -> None:
    assert matches.get_last_synced_at(database, *SCOPE) is None
    add_match(database, 1)
    add_match(database, 2, provider="api-football", leagueId=39)
    with database.connect() as connection:
        latest = connection.execute(
            text("SELECT MAX(updated_at) FROM matches WHERE provider = 'football-data'")
        ).scalar_one()
    synced = matches.get_last_synced_at(database, *SCOPE)
    assert synced == latest
    assert synced is not None
    assert synced.tzinfo is not None
    assert matches.get_last_synced_at(database, "fixtures", 9999, 2026) is None


# ---- Predictions ----


def test_a_prediction_is_created_read_updated_and_deleted(database: Database) -> None:
    alice = add_user(database)
    match_id = add_match(database, 1)

    prediction_id = predictions.create_prediction(
        database, user_id=alice, match_id=match_id, predicted_outcome="HOME", predicted_home_score=2,
        predicted_away_score=1,
    )  # fmt: skip
    assert isinstance(prediction_id, int)
    created = predictions.find_prediction_with_match(database, prediction_id, alice)
    assert created is not None
    assert list(created) == [
        "id", "predictedOutcome", "predictedHomeScore", "predictedAwayScore", "createdAt", "updatedAt", "match"
    ]  # fmt: skip
    assert (created["predictedOutcome"], created["predictedHomeScore"], created["predictedAwayScore"]) == ("HOME", 2, 1)

    assert predictions.update_prediction(database, prediction_id, alice, predicted_outcome="DRAW") is True
    updated = predictions.find_prediction_for_user_and_match(database, alice, match_id)
    assert updated is not None
    assert (updated["predictedOutcome"], updated["predictedHomeScore"], updated["predictedAwayScore"]) == (
        "DRAW", None, None
    )  # fmt: skip
    assert updated["updatedAt"] >= created["updatedAt"]
    assert updated["createdAt"] == created["createdAt"]

    assert predictions.delete_prediction(database, prediction_id, alice) is True
    assert predictions.find_prediction_with_match(database, prediction_id, alice) is None
    assert predictions.delete_prediction(database, prediction_id, alice) is False


def test_the_joined_match_keeps_postgresql_timestamp_text(database: Database) -> None:
    alice = add_user(database)
    match_id = add_match(database, 1, homeScore=2, awayScore=0, status="FT", round=None)
    predictions.create_prediction(database, user_id=alice, match_id=match_id, predicted_outcome="AWAY")
    found = predictions.find_prediction_for_user_and_match(database, alice, match_id)
    assert found is not None
    nested = found["match"]
    assert list(nested) == [
        "id", "externalMatchId", "competition", "competitionLogo", "round", "homeTeam", "homeTeamLogo",
        "awayTeam", "awayTeamLogo", "kickoffAt", "status", "homeScore", "awayScore",
    ]  # fmt: skip
    assert (nested["id"], nested["homeScore"], nested["awayScore"], nested["round"]) == (match_id, 2, 0, None)

    # Top-level times are datetimes; the nested kickoffAt is PostgreSQL's text in the session
    # time zone, exactly what Express returns (no "Z": the offset of the server's time zone).
    assert isinstance(found["createdAt"], datetime)
    assert isinstance(nested["kickoffAt"], str)
    with database.connect() as connection:
        postgres_text = connection.execute(
            text("SELECT to_json(kickoff_at) #>> '{}' FROM matches WHERE id = :id"), {"id": match_id}
        ).scalar_one()
    assert nested["kickoffAt"] == postgres_text
    assert datetime.fromisoformat(nested["kickoffAt"]) == KICKOFF_UTC


def test_predictions_are_listed_by_kickoff_then_id_newest_first(database: Database) -> None:
    alice = add_user(database)
    early = add_match(database, 1, kickoffAt="2026-08-14T19:00:00Z")
    late = add_match(database, 2, kickoffAt="2026-08-28T19:00:00Z")
    tie = add_match(database, 3, kickoffAt="2026-08-28T19:00:00Z")
    ids = [
        predictions.create_prediction(database, user_id=alice, match_id=match_id, predicted_outcome="HOME")
        for match_id in (early, late, tie)
    ]
    listed = predictions.find_predictions_by_user(database, alice)
    assert [prediction["id"] for prediction in listed] == [ids[2], ids[1], ids[0]]


def test_users_never_see_or_change_each_others_predictions(database: Database) -> None:
    alice = add_user(database)
    bob = add_user(database, name="Synthetic Bob", email="bob@example.invalid")
    match_id = add_match(database, 1)
    alices = predictions.create_prediction(
        database, user_id=alice, match_id=match_id, predicted_outcome="HOME", predicted_home_score=1,
        predicted_away_score=0,
    )  # fmt: skip

    assert predictions.find_predictions_by_user(database, bob) == []
    assert predictions.find_prediction_for_user_and_match(database, bob, match_id) is None
    assert predictions.find_prediction_with_match(database, alices, bob) is None
    assert predictions.update_prediction(database, alices, bob, predicted_outcome="AWAY") is False
    assert predictions.delete_prediction(database, alices, bob) is False

    unchanged = predictions.find_prediction_with_match(database, alices, alice)
    assert unchanged is not None
    assert (unchanged["predictedOutcome"], unchanged["predictedHomeScore"]) == ("HOME", 1)

    # Bob may predict the same match: the unique rule is per user.
    bobs = predictions.create_prediction(database, user_id=bob, match_id=match_id, predicted_outcome="DRAW")
    assert [prediction["id"] for prediction in predictions.find_predictions_by_user(database, bob)] == [bobs]


def test_find_by_id_tells_missing_from_someone_elses_and_returns_no_content(database: Database) -> None:
    alice = add_user(database)
    match_id = add_match(database, 1)
    prediction_id = predictions.create_prediction(database, user_id=alice, match_id=match_id, predicted_outcome="HOME")

    owner = predictions.find_prediction_by_id(database, prediction_id)
    assert owner == {"id": prediction_id, "userId": alice, "matchId": match_id}
    assert list(owner) == ["id", "userId", "matchId"]  # ownership only: no outcome, scores or match
    assert predictions.find_prediction_by_id(database, 999_999) is None


def test_a_second_prediction_for_the_same_match_is_refused_with_23505(database: Database) -> None:
    alice = add_user(database)
    match_id = add_match(database, 1)
    predictions.create_prediction(database, user_id=alice, match_id=match_id, predicted_outcome="HOME")
    with pytest.raises(IntegrityError) as caught:
        predictions.create_prediction(database, user_id=alice, match_id=match_id, predicted_outcome="DRAW")
    assert sqlstate(caught) == "23505"
    assert caught.value.orig.diag.constraint_name == "predictions_user_match_key"  # type: ignore[union-attr]


def test_predictions_for_missing_users_or_matches_are_refused_with_23503(database: Database) -> None:
    alice = add_user(database)
    match_id = add_match(database, 1)
    with pytest.raises(IntegrityError) as missing_match:
        predictions.create_prediction(database, user_id=alice, match_id=999_999, predicted_outcome="HOME")
    with pytest.raises(IntegrityError) as missing_user:
        predictions.create_prediction(database, user_id=999_999, match_id=match_id, predicted_outcome="HOME")
    assert sqlstate(missing_match) == sqlstate(missing_user) == "23503"


@pytest.mark.parametrize(
    ("outcome", "home", "away"),
    [
        ("HOME", 0, 1),  # the score disagrees with the outcome
        ("DRAW", 1, None),  # only one score
        ("HOME", 21, 0),  # above 20
        ("WIN", None, None),  # not an outcome
    ],
)
def test_prediction_rules_are_enforced_with_23514(database: Database, outcome: Any, home: int, away: int) -> None:
    alice = add_user(database)
    match_id = add_match(database, 1)
    with pytest.raises(IntegrityError) as caught:
        predictions.create_prediction(
            database, user_id=alice, match_id=match_id, predicted_outcome=outcome, predicted_home_score=home,
            predicted_away_score=away,
        )  # fmt: skip
    assert sqlstate(caught) == "23514"
    assert predictions.find_predictions_by_user(database, alice) == []


def test_a_rejected_update_leaves_the_prediction_unchanged(database: Database) -> None:
    alice = add_user(database)
    match_id = add_match(database, 1)
    prediction_id = predictions.create_prediction(database, user_id=alice, match_id=match_id, predicted_outcome="DRAW")
    with pytest.raises(IntegrityError) as caught:
        predictions.update_prediction(
            database, prediction_id, alice, predicted_outcome="HOME", predicted_home_score=0, predicted_away_score=0
        )
    assert sqlstate(caught) == "23514"
    unchanged = predictions.find_prediction_with_match(database, prediction_id, alice)
    assert unchanged is not None
    assert unchanged["predictedOutcome"] == "DRAW"


def test_missing_predictions_give_none_false_or_an_empty_list(database: Database) -> None:
    alice = add_user(database)
    assert predictions.find_predictions_by_user(database, alice) == []
    assert predictions.find_prediction_for_user_and_match(database, alice, 999_999) is None
    assert predictions.find_prediction_with_match(database, 999_999, alice) is None
    assert predictions.update_prediction(database, 999_999, alice, predicted_outcome="HOME") is False
    assert predictions.delete_prediction(database, 999_999, alice) is False


def test_deleting_a_user_or_match_removes_their_predictions(database: Database) -> None:
    # ON DELETE CASCADE from the schema, unchanged; the repositories never delete users or matches.
    alice = add_user(database)
    match_id = add_match(database, 1)
    prediction_id = predictions.create_prediction(database, user_id=alice, match_id=match_id, predicted_outcome="HOME")
    with database.transaction() as connection:
        connection.execute(text("DELETE FROM matches WHERE id = :id"), {"id": match_id})
    assert predictions.find_prediction_by_id(database, prediction_id) is None


# ---- Errors, connections and health ----


def test_errors_keep_their_sqlstate_and_hide_the_sql_parameters(database: Database) -> None:
    add_user(database, email="alice@example.invalid")
    with pytest.raises(IntegrityError) as caught:
        users.create_user(database, name="Second", email="ALICE@example.invalid", password_hash=MARKED_HASH)
    message = str(caught.value)
    assert sqlstate(caught) == "23505"
    assert "[SQL parameters hidden" in message
    assert MARKED_HASH not in message
    # PostgreSQL's own DETAIL line repeats the conflicting key (the email). Express keeps it in
    # error.detail, away from error.message; psycopg puts it in str(error). Stage 4 must log
    # only the SQLSTATE and constraint name of such errors, never str(error).
    assert caught.value.orig.diag.message_detail is not None  # type: ignore[union-attr]
    assert "alice@example.invalid" in message.lower()


def test_failures_return_every_connection_to_the_pool(database: Database) -> None:
    alice = add_user(database)
    match_id = add_match(database, 1)
    for attempt in range(6):  # more than the test pool (2 + 2) could lend at once
        with pytest.raises(IntegrityError):
            predictions.create_prediction(database, user_id=alice, match_id=match_id, predicted_outcome=NOT_AN_OUTCOME)
        with pytest.raises(IntegrityError):
            matches.upsert_matches(database, [synthetic_match(100 + attempt, homeTeamId=14, awayTeamId=14)])
    assert checked_out(database) == 0
    assert users.find_user_by_id(database, alice) is not None


def test_the_health_query_succeeds_on_the_test_database(database: Database) -> None:
    assert database_is_available(database) is True
    assert checked_out(database) == 0
