"""Loading the historical data into production: the refusals, and that a load is all or nothing.

These tests load only the reference data in place of the four imports, and expect the dataset it gives.
The complete load runs when OPENFOOTBALL_FILES and WIKIDATA_SNAPSHOT are set. What only a separate process
and another server can show (a killed process, a crashed server, the older application on the new schema) is
rehearsed by tests/release_rehearsal/rehearse_data_release.py.
"""

import io
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast

import pytest
from canonical_support import counts, empty_canonical_tables, needs_pinned_files
from sqlalchemy import Connection, text
from sqlalchemy.exc import OperationalError

from app.canonical import release
from app.canonical.dataset import dataset_identity
from app.canonical.ingestion import IngestionError
from app.canonical.load_reference import load_reference
from app.canonical.openfootball import read_manifest
from app.canonical.release import ExpectedDataset, PinnedSources, main, read_expected, run_load, run_verify
from app.config import Settings
from app.db.engine import Database
from app.db.migrations import CANONICAL_TABLES, head_revision
from app.db.release import ReleaseError

CREDENTIAL = "Synthetic-Release-Cred-77a1"
HOST = "ep-calm-lake-z9y8x7.eu-central-1.aws.neon.example"
URL = f"postgresql://app_owner:{CREDENTIAL}@{HOST}/appdb?sslmode=verify-full"
SOURCES = cast(PinnedSources, None)  # the imports are replaced

# ---- refused before a connection opens ----


def never_connect(_settings: Settings) -> Database:
    raise AssertionError("the command connected although it should have refused first")


def run(monkeypatch: pytest.MonkeyPatch, *argv: str, url: str = URL, app_env: str = "production") -> tuple[int, str]:
    for name in ("APP_ENV", "DATABASE_URL", "TEST_DATABASE_URL", "PGSERVICE", "PGHOSTADDR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("DATABASE_URL", url)
    stdout = io.StringIO()
    code = main(list(argv), environ=os.environ, stdout=stdout, open_database=never_connect)
    assert CREDENTIAL not in stdout.getvalue()
    return code, stdout.getvalue()


def inputs(folder: Path) -> list[str]:
    return ["--files", str(folder), "--snapshot", str(folder / "snapshot.json")]


@pytest.mark.parametrize("action", ["check", "load"])
@pytest.mark.parametrize("confirm", [None, "appdb", f"other@{HOST}", "appdb@elsewhere.example"])
def test_a_load_needs_the_exact_confirmation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, action: str, confirm: str | None
) -> None:
    confirmation = [] if confirm is None else ["--confirm", confirm]
    code, output = run(monkeypatch, action, *inputs(tmp_path), *confirmation)
    assert (code, f"--confirm must be exactly appdb@{HOST}" in output) == (1, True)


def test_the_rules_of_the_release_command_apply(monkeypatch: pytest.MonkeyPatch) -> None:
    for url, app_env, expected in (
        (URL, "development", "APP_ENV=production"),
        (URL.replace("z9y8x7", "z9y8x7-pooler"), "production", "direct endpoint"),
        (URL.replace("verify-full", "require"), "production", "verify-full"),
    ):
        code, output = run(monkeypatch, "verify", url=url, app_env=app_env)
        assert (code, expected in output) == (1, True)


def test_a_load_needs_its_files(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert run(monkeypatch, "load", "--confirm", f"appdb@{HOST}")[0] == 2
    code, output = run(monkeypatch, "load", *inputs(tmp_path), "--confirm", f"appdb@{HOST}")
    assert (code, "nothing is downloaded" in output) == (1, True)
    assert list(tmp_path.iterdir()) == []


def test_a_file_with_another_content_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    first = read_manifest()[0]
    stored = tmp_path / first.repository / first.path
    stored.parent.mkdir(parents=True)
    stored.write_text("{}")
    code, output = run(monkeypatch, "load", *inputs(tmp_path), "--confirm", f"appdb@{HOST}")
    assert (code, "does not have the checksum of the manifest" in output) == (1, True)


def test_the_expected_dataset_belongs_to_the_newest_schema() -> None:
    expected = read_expected()
    assert expected.schema_revision == head_revision()
    assert set(expected.rows) == set(CANONICAL_TABLES) - {"ingestion_runs"}


def test_the_application_does_not_load_the_importers() -> None:
    """Starting or deploying the API can neither import historical data nor need the source files."""
    code = "import sys, app.main; print([n for n in sys.modules if n.startswith('app.canonical.') and "
    code += "n.rsplit('.', 1)[1].startswith(('import_', 'load_', 'fetch_', 'release', 'command'))])"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60)
    assert result.stdout.strip() == "[]"


# ---- all or nothing ----


@pytest.fixture
def empty(database: Database) -> Iterator[Database]:
    empty_canonical_tables(database)
    yield database
    empty_canonical_tables(database)
    with database.transaction() as connection:
        connection.execute(text("DELETE FROM users"))


@pytest.fixture
def expected(empty: Database) -> ExpectedDataset:
    """What the reference data alone gives."""
    with empty.connect() as connection:  # rolled back
        load_reference(connection, apply=True)
        return ExpectedDataset(dataset_identity(connection).dataset_id, head_revision(), release.row_counts(connection))


def importing(monkeypatch: pytest.MonkeyPatch, more: Callable[[Connection], None] = lambda _connection: None) -> None:
    def import_all(connection: Connection, _sources: PinnedSources, _out: release.Out) -> int:
        result = load_reference(connection, apply=True)
        more(connection)
        return result.inserted + result.updated

    monkeypatch.setattr(release, "import_all", import_all)


def nothing_stored(database: Database) -> bool:
    return not any(counts(database).values())


@pytest.mark.database
def test_a_load_commits_once_and_a_check_never(
    empty: Database, expected: ExpectedDataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    importing(monkeypatch)
    lines: list[str] = []
    assert run_load(empty, SOURCES, expected, apply=False, out=lines.append) == 0
    assert (lines[-1], nothing_stored(empty)) == ("check passed: rolled back, nothing changed", True)
    assert run_verify(empty, expected, lines.append) == 1

    assert run_load(empty, SOURCES, expected, apply=True, out=lines.append) == 0
    assert lines[-1] == "committed"
    assert run_verify(empty, expected, lines.append) == 0
    before = counts(empty)
    assert before["ingestion_runs"] == 1

    assert run_load(empty, SOURCES, expected, apply=True, out=lines.append) == 0
    assert lines[-1] == "nothing to do: the dataset is already there"
    assert counts(empty) == before  # not even another entry in the log


def _extra_team(connection: Connection) -> None:
    connection.execute(text("INSERT INTO teams (name, country_code) VALUES ('Nowhere FC', 'ENG')"))


def _other_value(connection: Connection) -> None:
    connection.execute(text("UPDATE competitions SET name = 'Other' WHERE key = 'premier-league'"))


def _revision_of(source: str) -> Callable[[Connection], None]:
    def add(connection: Connection) -> None:
        connection.execute(
            text("INSERT INTO source_revisions (source_id, locator, revision, content_sha256, licence_name,"
                 " retrieved_at) SELECT id, 'page', '1', repeat('a', 64), 'none', now() FROM data_sources"
                 " WHERE key = :source"),
            {"source": source},
        )  # fmt: skip

    return add


def _provider_number(connection: Connection) -> None:
    connection.execute(
        text("INSERT INTO competition_external_ids (source_id, external_id, competition_id)"
             " SELECT d.id, '1', c.id FROM data_sources d, competitions c"
             " WHERE d.key = 'football-data-org' AND c.key = 'premier-league'")
    )  # fmt: skip


def _user(connection: Connection) -> None:
    connection.execute(text("INSERT INTO users (name, email, password_hash) VALUES ('Ann', 'ann@example.test', 'x')"))


@pytest.mark.database
@pytest.mark.parametrize(
    ("more", "message"),
    [
        (_extra_team, "teams: 1 rows instead of 0"),
        (_other_value, "dataset "),
        (_revision_of("wikipedia"), "source_revisions: 1 rows from wikipedia, which does not allow storing"),
        (_revision_of("uefa"), "source_revisions: 1 rows from uefa, which does not allow storing"),
        (_provider_number, "competition_external_ids: 1 rows from football-data-org, which does not allow storing"),
        (_user, "rows of users, matches or predictions were written"),
    ],
)
def test_another_result_is_rolled_back(
    empty: Database,
    expected: ExpectedDataset,
    monkeypatch: pytest.MonkeyPatch,
    more: Callable[[Connection], None],
    message: str,
) -> None:
    importing(monkeypatch, more)
    with pytest.raises(ReleaseError, match="rolled back, nothing changed") as caught:
        run_load(empty, SOURCES, expected, apply=True, out=lambda _line: None)
    assert message in str(caught.value)
    assert nothing_stored(empty)
    with empty.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM users")).scalar_one() == 0


@pytest.mark.database
def test_a_user_who_registers_during_a_load_does_not_stop_it(
    empty: Database, expected: ExpectedDataset, monkeypatch: pytest.MonkeyPatch
) -> None:
    def register(_connection: Connection) -> None:
        with empty.transaction() as other:
            _user(other)

    importing(monkeypatch, register)
    assert run_load(empty, SOURCES, expected, apply=True, out=lambda _line: None) == 0
    with empty.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM users")).scalar_one() == 1


@pytest.mark.database
@pytest.mark.parametrize("error", [IngestionError("stopped"), KeyboardInterrupt()])
def test_a_load_that_stops_halfway_leaves_nothing(
    empty: Database, expected: ExpectedDataset, monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    def stop(_connection: Connection) -> None:
        raise error

    importing(monkeypatch, stop)
    with pytest.raises(type(error)):
        run_load(empty, SOURCES, expected, apply=True, out=lambda _line: None)
    assert nothing_stored(empty)
    importing(monkeypatch)
    assert run_load(empty, SOURCES, expected, apply=True, out=lambda _line: None) == 0  # simply again


def test_an_unconfirmed_commit_is_not_called_a_failure() -> None:
    def lost() -> None:
        raise OperationalError("COMMIT", {}, Exception("connection lost"))

    with pytest.raises(ReleaseError, match="Run verify"):
        release._commit(lost)


@pytest.mark.database
@needs_pinned_files
@pytest.mark.skipif("WIKIDATA_SNAPSHOT" not in os.environ, reason="needs the pinned snapshot (WIKIDATA_SNAPSHOT)")
def test_the_complete_load(empty: Database) -> None:
    sources = release.read_sources(Path(os.environ["OPENFOOTBALL_FILES"]), Path(os.environ["WIKIDATA_SNAPSHOT"]))
    lines: list[str] = []
    assert run_load(empty, sources, read_expected(), apply=True, out=lines.append) == 0
    assert run_verify(empty, read_expected(), lines.append) == 0
    with empty.connect() as connection:
        # The project's own decisions beside two sources in the public domain: nothing of UEFA or football-data.org.
        assert set(release.rows_by_source(connection)) == {"openfootball", "wikidata", "project"}
        origins = "SELECT DISTINCT d.key FROM fixture_results r JOIN data_sources d ON d.id = r.source_id"
        assert connection.execute(text(origins)).scalars().all() == ["openfootball"]
    assert run_load(empty, sources, read_expected(), apply=True, out=lines.append) == 0
    assert lines[-1] == "nothing to do: the dataset is already there"
