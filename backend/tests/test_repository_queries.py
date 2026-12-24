"""Unit tests for the repositories: no database or network (the conftest refuses both).

The SQL check reads the Express models of v1.0.0 and confirms that each Python query is the
same SQL with only the placeholders renamed: whitespace is ignored, `$1` and `:name` both
count as one parameter, and `${CONSTANT}` is expanded from the JavaScript file itself.

Express was retired from develop in Stage 7, so tests/express_v1/ keeps byte-exact copies of
the four source files this needs, and their SHA-256 hashes are pinned below. To confirm a hash
against the release: `git show v1.0.0:server/src/models/userModel.js | shasum -a 256`.
"""

import ast
import hashlib
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from sqlalchemy import TextClause
from sqlalchemy.exc import OperationalError, TimeoutError

from app.auth import repository as users
from app.db import health
from app.db.engine import Database, DatabaseConfigurationError
from app.matches import repository as matches
from app.predictions import repository as predictions
from app.test_database_guard import UnsafeTestDatabaseError

EXPRESS_V1 = Path(__file__).resolve().parent / "express_v1"
# server/src/<path> at v1.0.0 -> SHA-256 of the copy in tests/express_v1/.
EXPRESS_V1_FILES = {
    "models/userModel.js": "5589e29ef5c63f0e0a13b7c62ac3d094ac3fa022f8f84d6d951c3c83a6b556e2",
    "models/matchModel.js": "d1a6c09dcdea527d09c8ac373a45dd9367747e9e29869647ed9422a33f84157f",
    "models/predictionModel.js": "0f6fe3e1ad587d0c7101a5720e6a11abac1ef582fa51c385f4ee80df389b0197",
    "controllers/healthController.js": "046ea0ad047b659b4e46ee5000177e2b378e083e2408e6c12ea7a902f8aba11d",
}
APP_DIR = Path(__file__).resolve().parents[1] / "app"

QUERIES: dict[str, tuple[str, list[TextClause]]] = {
    "users": (
        "models/userModel.js",
        [users.CREATE_USER, users.FIND_USER_WITH_HASH_BY_EMAIL, users.FIND_USER_BY_ID, users.EMAIL_EXISTS],
    ),
    "matches": (
        "models/matchModel.js",
        [matches.UPSERT_MATCH, matches.FIND_MATCHES_BY_SEASON, matches.FIND_MATCH_BY_ID, matches.GET_LAST_SYNCED_AT],
    ),
    "predictions": (
        "models/predictionModel.js",
        [
            predictions.FIND_PREDICTIONS_BY_USER,
            predictions.FIND_PREDICTION_FOR_USER_AND_MATCH,
            predictions.FIND_PREDICTION_BY_ID,
            predictions.FIND_PREDICTION_WITH_MATCH,
            predictions.CREATE_PREDICTION,
            predictions.UPDATE_PREDICTION,
            predictions.DELETE_PREDICTION,
        ],
    ),
    "health": ("controllers/healthController.js", [health.PING]),
}


def normalise(sql: str) -> str:
    # Placeholders first: once the whitespace is gone, a name would run into the next word.
    with_markers = re.sub(r"\$\d+|(?<!:):[A-Za-z_]\w*", "?", sql)
    return re.sub(r"\s+", "", with_markers)


def express_source(relative_path: str) -> str:
    """The v1.0.0 source of server/src/<relative_path>."""
    return (EXPRESS_V1 / Path(relative_path).name).read_text(encoding="utf-8")


def test_the_express_sources_are_the_v1_files() -> None:
    assert sorted(path.name for path in EXPRESS_V1.iterdir()) == sorted(Path(name).name for name in EXPRESS_V1_FILES)
    for relative_path, digest in EXPRESS_V1_FILES.items():
        data = (EXPRESS_V1 / Path(relative_path).name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == digest, relative_path


def expanded_javascript(relative_path: str) -> str:
    source = express_source(relative_path)
    constants = dict(re.findall(r"const ([A-Z_]+) = (?:`([^`]*)`|'[^']*');", source))
    quoted = dict(re.findall(r"const ([A-Z_]+) = '([^']*)';", source))
    values = {name: value or quoted.get(name, "") for name, value in constants.items()}
    return re.sub(r"\$\{([A-Z_]+)\}", lambda match: values[match.group(1)], source)


@pytest.mark.parametrize("domain", list(QUERIES))
def test_every_query_is_the_express_sql_with_named_parameters(domain: str) -> None:
    relative_path, queries = QUERIES[domain]
    javascript = normalise(expanded_javascript(relative_path))
    for query in queries:
        assert is_whole_javascript_string(normalise(query.text), javascript), query.text


def is_whole_javascript_string(sql: str, javascript: str) -> bool:
    # The quotes around it make the match exact: a query cut short (say, without its owner
    # filter) is only a prefix of the Express string and does not match.
    return any(f"{quote}{sql}{quote}" in javascript for quote in "'`")


def test_the_comparison_notices_a_changed_or_shortened_query() -> None:
    javascript = normalise(expanded_javascript("models/predictionModel.js"))
    original = predictions.DELETE_PREDICTION.text
    assert is_whole_javascript_string(normalise(original), javascript)
    assert not is_whole_javascript_string(normalise("DELETE FROM predictions WHERE id = :id"), javascript)
    reordered = predictions.FIND_PREDICTIONS_BY_USER.text.replace("kickoff_at DESC", "kickoff_at ASC")
    assert not is_whole_javascript_string(normalise(reordered), javascript)


def test_the_query_inventory_has_the_sixteen_express_operations() -> None:
    assert sum(len(queries) for _, queries in QUERIES.values()) == 16


def test_the_shared_column_lists_match_express() -> None:
    assert normalise(users.PUBLIC_COLUMNS) in normalise(express_source("models/userModel.js"))
    assert normalise(matches.MATCH_COLUMNS) in normalise(express_source("models/matchModel.js"))
    assert normalise(predictions.PREDICTION_WITH_MATCH) in normalise(express_source("models/predictionModel.js"))


def test_the_upsert_sends_the_fields_in_the_express_order() -> None:
    source = express_source("models/matchModel.js")
    javascript_fields = re.findall(r"\bm\.(\w+)", source)
    assert tuple(javascript_fields) == matches.UPSERT_FIELDS
    placeholders = re.findall(r":(\w+)", matches.UPSERT_MATCH.text)
    assert tuple(placeholders) == matches.UPSERT_FIELDS


@pytest.mark.parametrize(
    "query",
    [
        predictions.FIND_PREDICTIONS_BY_USER,
        predictions.FIND_PREDICTION_FOR_USER_AND_MATCH,
        predictions.FIND_PREDICTION_WITH_MATCH,
        predictions.UPDATE_PREDICTION,
        predictions.DELETE_PREDICTION,
    ],
)
def test_every_user_scoped_prediction_query_filters_by_owner_in_sql(query: TextClause) -> None:
    where = query.text.split("WHERE", 1)[1]
    assert re.search(r"\b(p\.)?user_id = :user_id\b", where), query.text


def test_the_unfiltered_lookup_returns_only_ownership_columns() -> None:
    select = predictions.FIND_PREDICTION_BY_ID.text.split("FROM", 1)[0]
    assert normalise(select) == normalise('SELECT id, user_id AS "userId", match_id AS "matchId"')


def test_only_the_login_lookup_selects_the_password_hash() -> None:
    selecting_hash = [query for query in QUERIES["users"][1] if "password_hash AS" in query.text]
    assert selecting_hash == [users.FIND_USER_WITH_HASH_BY_EMAIL]
    assert "password_hash" not in users.PUBLIC_COLUMNS


def _imported_packages(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    return {
        name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in ([alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or ""])
    }


@pytest.mark.parametrize(
    "path",
    [
        *(f"{package}/repository.py" for package in ("auth", "matches", "predictions")),
        *(f"db/{path.name}" for path in sorted((APP_DIR / "db").glob("*.py"))),
    ],
)
def test_repositories_do_not_depend_on_fastapi_or_http(path: str) -> None:
    assert _imported_packages(APP_DIR / path).isdisjoint({"fastapi", "starlette", "httpx2", "jwt", "bcrypt"}), path


def test_the_auth_domain_modules_know_nothing_of_http() -> None:
    """Tokens, passwords, validation, the rate limiter and the service are plain Python: the
    HTTP layer (app.api) calls them, never the other way round."""
    for path in sorted((APP_DIR / "auth").glob("*.py")):
        imported = _imported_packages(path)
        assert imported.isdisjoint({"fastapi", "starlette", "httpx2"}), path
        assert not any(name.startswith("app.api") for name in _module_imports(path)), path


def _module_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    return {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}


class RefusingDatabase(Database):
    """A Database whose every connection attempt raises the given error."""

    def __init__(self, error: BaseException) -> None:
        self.error = error
        self.attempts = 0

    @contextmanager
    def connect(self) -> Iterator[object]:  # type: ignore[override]
        self.attempts += 1
        raise self.error
        yield  # pragma: no cover - makes this a generator

    transaction = connect  # type: ignore[assignment]


def test_an_empty_upsert_opens_no_connection() -> None:
    database = RefusingDatabase(AssertionError("connected"))
    assert matches.upsert_matches(database, []) == 0
    assert database.attempts == 0


def test_missing_upsert_fields_are_sent_as_null_and_extra_fields_are_ignored() -> None:
    parameters = matches._upsert_parameters({"provider": "fixtures", "externalMatchId": 1, "unexpected": "x"})
    assert tuple(parameters) == matches.UPSERT_FIELDS
    assert parameters["provider"] == "fixtures"
    assert parameters["venue"] is None
    assert "unexpected" not in parameters


@pytest.mark.parametrize(
    "error",
    [
        OperationalError("SELECT 1", None, Exception("server closed the connection")),
        TimeoutError("QueuePool limit reached"),
        DatabaseConfigurationError("Refusing the database connection: wrong role"),
    ],
)
def test_the_health_query_reports_an_unreachable_database_as_unavailable(error: BaseException) -> None:
    assert health.database_is_available(RefusingDatabase(error)) is False


@pytest.mark.parametrize(
    "error",
    [UnsafeTestDatabaseError("Lost the test database lock session."), RuntimeError("a programming error")],
)
def test_the_health_query_does_not_hide_other_errors(error: BaseException) -> None:
    with pytest.raises(type(error)):
        health.database_is_available(RefusingDatabase(error))
