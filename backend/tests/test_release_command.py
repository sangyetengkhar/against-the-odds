"""The release migration command's refusals, which all happen before any connection opens.

What it does on a real database (fresh build, adoption with data, incompatible schemas, failures,
concurrency, repeated runs) is rehearsed on a disposable TLS server by
tests/release_rehearsal/rehearse_migrations.py, which runs this command as a separate process.
"""

import io
import os

import pytest

from app.config import Settings
from app.db.engine import Database
from app.db.release import Snapshot, main, preserved

CREDENTIAL = "Synthetic-Release-Cred-77a1"
HOST = "ep-calm-lake-z9y8x7.eu-central-1.aws.neon.example"
URL = f"postgresql://app_owner:{CREDENTIAL}@{HOST}/appdb?sslmode=verify-full"
POOLED = URL.replace("ep-calm-lake-z9y8x7", "ep-calm-lake-z9y8x7-pooler")


def never_connect(_settings: Settings) -> Database:
    raise AssertionError("the command connected although it should have refused first")


def run(monkeypatch: pytest.MonkeyPatch, *argv: str, **environ: str) -> tuple[int, str]:
    for name in ("APP_ENV", "DATABASE_URL", "TEST_DATABASE_URL", "PGSERVICE", "PGHOSTADDR"):
        monkeypatch.delenv(name, raising=False)
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    stdout = io.StringIO()

    code = main(list(argv), environ=os.environ, stdout=stdout, open_database=never_connect)
    output = stdout.getvalue()
    assert CREDENTIAL not in output
    return code, output


def test_app_env_must_be_production(monkeypatch: pytest.MonkeyPatch) -> None:
    code, output = run(monkeypatch, "inspect", DATABASE_URL=URL)
    assert code == 1
    assert "APP_ENV=production" in output


def test_backend_env_file_is_never_read(monkeypatch: pytest.MonkeyPatch) -> None:
    # backend/.env names the development database; without DATABASE_URL in the environment the
    # command must refuse rather than fall back to it.
    code, output = run(monkeypatch, "inspect", APP_ENV="production")
    assert code == 1
    assert "DATABASE_URL" in output


def test_the_test_database_url_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    code, output = run(monkeypatch, "inspect", APP_ENV="production", DATABASE_URL=URL, TEST_DATABASE_URL=URL)
    assert code == 1
    assert "TEST_DATABASE_URL" in output


def test_the_pooled_endpoint_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    code, output = run(monkeypatch, "inspect", APP_ENV="production", DATABASE_URL=POOLED)
    assert code == 1
    assert "direct endpoint" in output


def test_unverified_tls_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    url = URL.replace("verify-full", "require")
    code, output = run(monkeypatch, "inspect", APP_ENV="production", DATABASE_URL=url)
    assert (code, "verify-full" in output) == (1, True)


@pytest.mark.parametrize("action", ["adopt", "upgrade"])
@pytest.mark.parametrize("confirm", [None, "appdb", f"other@{HOST}", "appdb@elsewhere.example", f"APPDB@{HOST}"])
def test_changes_need_the_exact_confirmation(monkeypatch: pytest.MonkeyPatch, action: str, confirm: str | None) -> None:
    argv = [action] if confirm is None else [action, "--confirm", confirm]
    code, output = run(monkeypatch, *argv, APP_ENV="production", DATABASE_URL=URL)
    assert code == 1
    assert f"--confirm must be exactly appdb@{HOST}" in output


def test_the_target_is_shown_without_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    _code, output = run(monkeypatch, "adopt", APP_ENV="production", DATABASE_URL=URL)
    assert output.splitlines()[0] == f"database appdb on {HOST}:5432 as app_owner"


def test_unknown_actions_are_a_usage_error(monkeypatch: pytest.MonkeyPatch) -> None:
    code, _output = run(monkeypatch, "stamp", APP_ENV="production", DATABASE_URL=URL)
    assert code == 2


def test_preserved_compares_existing_rows_and_sequences() -> None:
    before = Snapshot((("users", 4), ("matches", 8)), (("users_id_seq", 5), ("matches_id_seq", 8)))
    assert preserved(before, before)
    assert not preserved(before, Snapshot((("users", 3), ("matches", 8)), before.sequences))
    assert not preserved(before, Snapshot(before.counts, (("users_id_seq", 6), ("matches_id_seq", 8))))
    assert not preserved(before, Snapshot(before.counts, (("users_id_seq", 5),)))
    fresh = Snapshot((), ())
    assert preserved(fresh, Snapshot((("users", 0),), (("users_id_seq", None),)))
    assert not preserved(fresh, Snapshot((("users", 1),), ()))
