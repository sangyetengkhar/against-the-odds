"""Rehearses the release migration command on the disposable TLS server (disposable_server.sh).

    PYTHONPATH=. uv run --locked python tests/release_rehearsal/rehearse_migrations.py <dir>

Every scenario starts from a freshly created `rehearsal` database (dropped and recreated by the
server's own admin role), then runs `python -m app.db.release` as a separate process with only
APP_ENV=production and the rehearsal URL in its environment, exactly as the owner would run it
against Neon. Synthetic data only. Never point this at any other server: it refuses every port
except the rehearsal server's, and the server exists only on this machine.

Scenarios: fresh initialisation; adoption of a V1 (schema.sql) database, empty and with synthetic
users, matches and predictions (rows, hashes, ids and sequences unchanged, new ids continue);
refusal of incompatible and partially migrated schemas; a failure in the middle (read-only
database) and its rollback; a held migration lock and two simultaneous adoptions; schema.sql run
again on the adopted database (what V1's build does after a rollback); repeated runs.
"""

import hashlib
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg

from app.db.migrations import BASELINE, MANAGED_TABLES, head_revision

HEAD = head_revision()
# The existing tables' sequences: later revisions add their own, which are not data being kept.
APPLICATION_SEQUENCES = (
    "SELECT sequencename, last_value FROM pg_sequences"
    " WHERE sequencename IN ('users_id_seq', 'matches_id_seq', 'predictions_id_seq') ORDER BY 1"
)

BACKEND = Path(__file__).resolve().parents[2]
SCHEMA_SQL = BACKEND.parent / "database" / "schema.sql"
# A bcryptjs hash of the synthetic password "secret123" (tests/auth_compat/vectors.json, cost 4).
SYNTHETIC_HASH = "$2b$04$abcdefghijklmnopqrstuu"
failures: list[str] = []


def report(name: str, passed: bool, detail: str = "") -> None:
    print(f"{'ok  ' if passed else 'FAIL'} {name}" + (f": {detail}" if detail else ""), flush=True)
    if not passed:
        failures.append(name)


def read_env(directory: Path) -> dict[str, str]:
    values = {}
    for line in (directory / "rehearsal.env").read_text().splitlines():
        name, _, value = line.partition("=")
        values[name] = value
    if values.get("REHEARSAL_PORT") in {"5432", "5433"}:
        raise SystemExit("refusing: the rehearsal server must not use the local PostgreSQL ports")
    return values


class Rehearsal:
    def __init__(self, env: Mapping[str, str]) -> None:
        self.admin_url = env["REHEARSAL_ADMIN_URL"]
        self.url = env["REHEARSAL_DATABASE_URL"]
        parts = urlsplit(self.url)
        self.confirm = f"{parts.path.lstrip('/')}@{parts.hostname}"

    def reset(self) -> None:
        with psycopg.connect(self.admin_url, autocommit=True) as admin:
            admin.execute("DROP DATABASE IF EXISTS rehearsal WITH (FORCE)")
            admin.execute("CREATE DATABASE rehearsal OWNER rehearsal_owner")

    def sql(self, statement: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        with psycopg.connect(self.url, autocommit=True) as connection:
            cursor = connection.execute(statement.encode() if not params else statement, params)
            return cursor.fetchall() if cursor.description else []

    def admin(self, statement: str) -> None:
        with psycopg.connect(self.admin_url, autocommit=True) as admin:
            admin.execute(statement.encode())

    def release(self, *arguments: str) -> tuple[int, str]:
        environ = {"APP_ENV": "production", "DATABASE_URL": self.url, "PATH": os.environ["PATH"]}
        if "HOME" in os.environ:
            environ["HOME"] = os.environ["HOME"]
        result = subprocess.run(
            [sys.executable, "-m", "app.db.release", *arguments],
            cwd=BACKEND,
            env=environ,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        output = result.stdout + result.stderr
        if "rehearsal_owner:" in output or "password" in output.lower():
            report("output never shows a credential", False, " ".join(arguments))
        return result.returncode, output

    def schema_sql(self) -> None:
        self.sql(SCHEMA_SQL.read_text())

    def tables(self) -> set[str]:
        rows = self.sql("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        return {row[0] for row in rows}

    def fingerprint(self) -> str:
        parts = []
        for table in ("users", "matches", "predictions"):
            rows = self.sql(f"SELECT count(*), md5(coalesce(string_agg(t::text, '|' ORDER BY id), '')) FROM {table} t")  # noqa: S608 - constant names
            parts.append(f"{table}={rows[0][0]}:{rows[0][1]}")
        sequences = self.sql(APPLICATION_SEQUENCES)
        parts.append(";".join(f"{name}={value}" for name, value in sequences))
        return hashlib.sha256("|".join(parts).encode()).hexdigest()

    def seed(self) -> None:
        for index in range(1, 6):
            self.sql(
                "INSERT INTO users (name, email, password_hash) VALUES (%s, %s, %s)",
                (f"Synthetic User {index}", f"user{index}@example.test", SYNTHETIC_HASH),
            )
        self.sql("DELETE FROM users WHERE id = 3")  # a gap, as in a real database
        for index in range(1, 9):
            self.sql(
                "INSERT INTO matches (provider, external_match_id, league_id, season, competition, home_team_id,"
                " home_team, away_team_id, away_team, kickoff_at, status, home_score, away_score)"
                " VALUES ('football-data', %s, 2021, 2026, 'Premier League', %s, %s, %s, %s,"
                " '2026-08-21T19:00:00Z', %s, %s, %s)",
                (
                    700000 + index,
                    index,
                    f"Home FC {index}",
                    index + 100,
                    f"Away FC {index}",
                    "FINISHED" if index < 5 else "TIMED",
                    1 if index < 5 else None,
                    0 if index < 5 else None,
                ),
            )
        for user_id, match_id, outcome in ((1, 1, "HOME"), (1, 5, "DRAW"), (2, 6, "AWAY"), (4, 1, "AWAY")):
            self.sql(
                "INSERT INTO predictions (user_id, match_id, predicted_outcome) VALUES (%s, %s, %s)",
                (user_id, match_id, outcome),
            )


def expect(name: str, result: tuple[int, str], status: int, *phrases: str) -> None:
    code, output = result
    missing = [phrase for phrase in phrases if phrase not in output]
    report(name, code == status and not missing, f"exit {code}" + (f", missing {missing}" if missing else ""))
    if code != status or missing:
        print("     " + output.replace("\n", "\n     "))


def scenario(title: str) -> Callable[[Callable[[Rehearsal], None]], Callable[[Rehearsal], None]]:
    def wrap(function: Callable[[Rehearsal], None]) -> Callable[[Rehearsal], None]:
        def run(rehearsal: Rehearsal) -> None:
            print(f"-- {title}", flush=True)
            rehearsal.reset()
            function(rehearsal)

        return run

    return wrap


@scenario("1. fresh initialisation")
def fresh(r: Rehearsal) -> None:
    expect("inspect an empty database", r.release("inspect"), 0, "schema: empty", "next: upgrade")
    expect("upgrade without --confirm is refused", r.release("upgrade"), 1, "--confirm must be exactly")
    report("nothing created by the refusal", r.tables() == set())
    expect(
        "upgrade builds the schema",
        r.release("upgrade", "--confirm", r.confirm),
        0,
        f"managed at {HEAD}",
        "committed",
    )
    report("the tables exist", r.tables() == {*MANAGED_TABLES, "alembic_version"})
    expect("inspect afterwards", r.release("inspect"), 0, f"managed at {HEAD}", "next: nothing to do")


@scenario("2. adoption of an empty V1 (schema.sql) database")
def adopt_empty(r: Rehearsal) -> None:
    r.schema_sql()
    expect("inspect: unmanaged", r.release("inspect"), 0, "schema: unmanaged", "next: adopt")
    expect("upgrade is refused on a V1 database", r.release("upgrade", "--confirm", r.confirm), 1, "run adopt")
    expect(
        "adopt with the wrong confirmation is refused",
        r.release("adopt", "--confirm", "neondb@elsewhere.example"),
        1,
        "Refused",
    )
    report("still unmanaged after refusals", "alembic_version" not in r.tables())
    expect("adopt", r.release("adopt", "--confirm", r.confirm), 0, f"managed at {HEAD}", "committed")


@scenario("3. adoption with synthetic users, matches and predictions")
def adopt_with_data(r: Rehearsal) -> None:
    r.schema_sql()
    r.seed()
    before = r.fingerprint()
    expect(
        "adopt", r.release("adopt", "--confirm", r.confirm), 0, "rows: users 4, matches 8, predictions 4", "committed"
    )
    report("rows, hashes, ids and sequence values unchanged", r.fingerprint() == before)
    new_id = r.sql(
        "INSERT INTO users (name, email, password_hash)"
        " VALUES ('After Adoption', 'after@example.test', %s) RETURNING id",
        (SYNTHETIC_HASH,),
    )
    report("new ids continue after the existing ones", new_id == [(6,)], str(new_id))
    duplicate = r.sql("SELECT count(*) FROM users WHERE lower(email) = 'user1@example.test'")
    report("existing constraints still hold", duplicate == [(1,)])


@scenario("4. incompatible and partially migrated schemas are refused")
def incompatible(r: Rehearsal) -> None:
    r.schema_sql()
    r.sql("ALTER TABLE predictions DROP CONSTRAINT predictions_user_match_key")
    expect(
        "inspect reports the difference",
        r.release("inspect"),
        1,
        "schema: incompatible",
        "predictions_user_match_key",
        "STOP",
    )
    expect("adopt is refused", r.release("adopt", "--confirm", r.confirm), 1, "adopt needs a schema.sql database")
    report("nothing was stamped", "alembic_version" not in r.tables())

    r.reset()
    r.schema_sql()
    r.sql("CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY)")
    r.sql("INSERT INTO alembic_version VALUES ('9999_unknown')")
    expect("an unknown revision is refused", r.release("upgrade", "--confirm", r.confirm), 1, "refused", "incompatible")
    report(
        "the unknown revision is left alone", r.sql("SELECT version_num FROM alembic_version") == [("9999_unknown",)]
    )

    r.reset()
    r.schema_sql()
    r.sql("ALTER TABLE matches ADD COLUMN extra text")
    expect("an extra column is refused", r.release("adopt", "--confirm", r.confirm), 1, "incompatible")


@scenario("5. a failure part-way rolls back completely")
def failure(r: Rehearsal) -> None:
    r.schema_sql()
    r.seed()
    before = r.fingerprint()
    r.admin("ALTER DATABASE rehearsal SET default_transaction_read_only = on")
    try:
        expect(
            "adopt fails on a read-only database",
            r.release("adopt", "--confirm", r.confirm),
            1,
            "sqlstate=25006",
            "nothing changed",
        )
    finally:
        r.admin("ALTER DATABASE rehearsal RESET default_transaction_read_only")
    report("nothing was stamped", "alembic_version" not in r.tables())
    report("data unchanged", r.fingerprint() == before)


@scenario("6. concurrent attempts")
def concurrent(r: Rehearsal) -> None:
    r.schema_sql()
    holding = threading.Event()
    done = threading.Event()

    def hold_lock() -> None:
        with psycopg.connect(r.url) as connection:
            connection.execute("SELECT pg_advisory_xact_lock(%s)", (0x41544F5F4D494752,))
            holding.set()
            done.wait(30)

    holder = threading.Thread(target=hold_lock, daemon=True)
    holder.start()
    holding.wait(10)
    expect(
        "a held migration lock makes adopt fail, not wait",
        r.release("adopt", "--confirm", r.confirm),
        1,
        "sqlstate=55P03",
    )
    done.set()
    holder.join(10)
    report("nothing was stamped", "alembic_version" not in r.tables())

    results: list[tuple[int, str]] = []
    threads = [
        threading.Thread(target=lambda: results.append(r.release("adopt", "--confirm", r.confirm))) for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(130)
    codes = sorted(code for code, _ in results)
    committed = sum("committed" in output for _, output in results)
    report("two simultaneous adoptions: both succeed, one commits", codes == [0, 0] and committed == 1, str(codes))
    report("exactly one version row", r.sql("SELECT version_num FROM alembic_version") == [(HEAD,)])


@scenario("7. V1 compatibility after adoption, and repeated runs")
def compatibility(r: Rehearsal) -> None:
    r.schema_sql()
    r.seed()
    expect("adopt", r.release("adopt", "--confirm", r.confirm), 0, "committed")
    before = r.fingerprint()
    r.schema_sql()  # what V1's Render build (npm run db:init) does after a rollback to Express
    report("schema.sql runs again on the adopted database without changing data", r.fingerprint() == before)
    expect("still managed afterwards", r.release("inspect"), 0, f"managed at {HEAD}")
    expect("adopt again: nothing to do", r.release("adopt", "--confirm", r.confirm), 0, "nothing to adopt")
    expect("upgrade again: nothing changes", r.release("upgrade", "--confirm", r.confirm), 0, "committed")
    report("data unchanged by the repeated runs", r.fingerprint() == before)


@scenario("8. a database at the baseline, as production is, upgraded to the latest revision")
def upgrade_from_baseline(r: Rehearsal) -> None:
    r.schema_sql()
    r.seed()
    # What the adoption at the v2.0.0 release left behind.
    r.sql("CREATE TABLE alembic_version (version_num varchar(32) NOT NULL CONSTRAINT alembic_version_pkc PRIMARY KEY)")
    r.sql("INSERT INTO alembic_version VALUES (%s)", (BASELINE,))
    before = r.fingerprint()
    expect("inspect", r.release("inspect"), 0, f"managed at {BASELINE}", f"next: upgrade to {HEAD}")
    expect("upgrade", r.release("upgrade", "--confirm", r.confirm), 0, f"managed at {HEAD}", "committed")
    report("rows, hashes, ids and sequence values unchanged", r.fingerprint() == before)


def main() -> int:
    rehearsal = Rehearsal(read_env(Path(sys.argv[1])))
    for run in (
        fresh,
        adopt_empty,
        adopt_with_data,
        incompatible,
        failure,
        concurrent,
        compatibility,
        upgrade_from_baseline,
    ):
        run(rehearsal)
    rehearsal.reset()
    print("all scenarios passed" if not failures else f"{len(failures)} failed: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
