"""The Phase 1 release, rehearsed on the disposable TLS server: migrations 0002-0007 and the historical data.

    (cd tests/release_rehearsal && PYTHONPATH=../.. uv run --locked python rehearse_data_release.py <phase> <dir>
        --main <copy> --v1 <copy> --files <folder> --snapshot <file>)

<dir> and --v1 as for rehearse_release.py. --main is a copy of the version that production runs (`git archive
origin/main backend`, with backend/.venv linked to this one's: the dependencies are the same). Phases:

release   Production's state: the older version's own schema and adoption (0001_baseline), 380 synthetic
          matches, users and predictions. Backup, restore. The new version on the old schema. Then, while the
          older version serves requests: a refused and a killed upgrade, the upgrade, refused, killed, cut off
          and crashed loads, the load, the load again. Then both versions on the result, compared answer by
          answer, version 1 as well, and a return to the old schema on a copy.
network   The load over a network with a delay (--round-trip-ms), to estimate its duration in production.

Nothing here can reach production: every URL comes from the disposable server's own file.
"""

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import psycopg
import rehearse_release as base
from rehearse_release import API_PORT, BACKEND, Rehearsal, api_server, report, restore_copy
from slow_network import SlowNetwork

from app.db.migrations import CANONICAL_TABLES

CONFIRM = "rehearsal@localhost"
SLOW_PORT = 5435
EXPECTED = json.loads((BACKEND / "app" / "canonical" / "expected_dataset.json").read_text())
# Only the release commands take advisory locks.
LOADS = (
    "SELECT {} FROM pg_locks l JOIN pg_stat_activity a USING (pid)"
    " WHERE l.locktype = 'advisory' AND l.granted AND a.datname = 'rehearsal'"
)


class DataRehearsal(Rehearsal):
    def __init__(self, directory: Path, v1: Path, main: Path, inputs: Sequence[str]) -> None:
        super().__init__(directory, v1)
        self.main = main
        self.inputs = list(inputs)
        self.settings = {"FOOTBALL_SYNC_ENABLED": "false"}  # as in production

    def start(self, *arguments: str, url: str | None = None, module: str = "app.canonical.release",
              code: str | None = None) -> subprocess.Popen[str]:  # fmt: skip
        environ = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "")}
        environ |= {"APP_ENV": "production", "DATABASE_URL": url or self.url}
        command = ["-c", code] if code else ["-m", module]
        return subprocess.Popen(
            [sys.executable, *command, *arguments],
            cwd=BACKEND,
            env=environ,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def data(self, action: str, *more: str, url: str | None = None, confirm: str = CONFIRM) -> tuple[int, str]:
        arguments = [action] if action == "verify" else [action, *self.inputs, "--confirm", confirm]
        process = self.start(*arguments, *more, url=url)
        output, _ = process.communicate(timeout=900)
        return process.returncode, output

    def slow_url(self) -> str:
        return self.url.replace(f":{self.port}/", f":{SLOW_PORT}/")

    @property
    def port(self) -> int:
        return int(base.values(self.directory)["REHEARSAL_PORT"])

    def historical_rows(self, url: str | None = None) -> int:
        tables = [name for (name,) in self.sql("SELECT tablename FROM pg_tables WHERE schemaname = 'public'", url=url)]
        known = {"users", "matches", "predictions", "alembic_version"}
        return sum(
            int(self.sql(f"SELECT count(*) FROM {table}", url=url)[0][0])  # noqa: S608 - names from the catalog
            for table in tables
            if table not in known
        )

    def revision(self) -> str:
        return str(self.sql("SELECT version_num FROM alembic_version")[0][0])

    def size(self) -> int:
        return int(self.sql("SELECT pg_database_size('rehearsal')")[0][0])


HOME = {"predictedOutcome": "HOME"}


class Visitors:
    """Requests that keep coming while something else happens: reading, and changing a prediction."""

    def __init__(self, token: str) -> None:
        self._headers = {"Authorization": f"Bearer {token}"}
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._visit, daemon=True)
        self.statuses: set[int] = set()
        self.slowest = 0.0
        self.count = 0

    def _visit(self) -> None:
        with httpx2.Client(base_url=f"http://127.0.0.1:{API_PORT}", timeout=60, headers=self._headers) as http:
            mine = http.get("/api/predictions").json()["data"][0]["id"]
            while not self._done.is_set():
                for method, path, body in (("GET", "/api/matches", None), ("PUT", f"/api/predictions/{mine}", HOME)):
                    started = time.perf_counter()
                    self.statuses.add(http.request(method, path, json=body).status_code)
                    self.slowest = max(self.slowest, (time.perf_counter() - started) * 1000)
                    self.count += 1
                time.sleep(0.01)

    def __enter__(self) -> Visitors:
        self._thread.start()
        return self

    def __exit__(self, *_error: object) -> None:
        self._done.set()
        self._thread.join(60)

    def check(self, during: str) -> None:
        report(
            f"users read and write during {during}",
            self.statuses == {200} and self.count > 0,
            f"{self.count} requests, slowest {self.slowest:.0f} ms",
        )


@contextmanager
def running(r: DataRehearsal, code: Path) -> Iterator[httpx2.Client]:
    r.code = code
    with api_server(r), httpx2.Client(base_url=f"http://127.0.0.1:{API_PORT}", timeout=60) as http:
        r.code = BACKEND  # only the server runs the other version
        yield http


def answers(r: DataRehearsal, token: str, code: Path) -> dict[str, tuple[int, str, str | None]]:
    """What the application says, byte for byte, about what does not change between the versions."""
    with running(r, code) as http:
        matches = [one["id"] for one in http.get("/api/matches").json()["data"]]
        paths = ["/", "/api/provider", "/api/matches", "/api/auth/me", "/api/predictions", "/api/nothing"]
        paths += [f"/api/matches?status={status}" for status in ("upcoming", "finished", "live")]
        for match in matches[::10]:
            paths += [f"/api/matches/{match}", f"/api/matches/{match}/analysis"]
        found = {}
        for path in paths:
            response = http.get(path, headers={"Authorization": f"Bearer {token}"})
            found[path] = (response.status_code, response.text, response.headers.get("etag"))
        return found


def wait_until(condition: Any, seconds: float = 20) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.1)
    return False


def quiet(r: DataRehearsal) -> bool:
    """No transaction of a release command is left on the server."""
    return r.admin(LOADS.format("count(*)")) == [(0,)]


def last(output: str) -> str:
    return output.strip().splitlines()[-1].strip() if output.strip() else "(no output)"


def production_state(r: DataRehearsal) -> dict[str, str]:
    print("-- production's state, made by the version that production runs", flush=True)
    r.admin("DROP DATABASE IF EXISTS rehearsal WITH (FORCE)")
    r.admin("CREATE DATABASE rehearsal OWNER rehearsal_owner")
    r.sql((r.v1 / "database" / "schema.sql").read_text())
    base.seed(r)
    r.code = r.main
    code, _ = r.release("adopt", "--confirm", CONFIRM)
    r.code = BACKEND
    report("the older version adopts the database", (code, r.revision()) == (0, "0001_baseline"), r.revision())
    before = r.fingerprint()
    print(f"     {before}")
    return before


def back_up(r: DataRehearsal, before: dict[str, str]) -> None:
    r.backup.parent.mkdir(mode=0o700, exist_ok=True)
    subprocess.run(
        [str(base.PG_BIN / "pg_dump"), "--format=custom", "--no-owner", "--no-privileges", f"--file={r.backup}", r.url],
        env=r.libpq_environment(r.url),
        check=True,
        timeout=300,
    )
    r.backup.chmod(0o600)
    digest = hashlib.sha256(r.backup.read_bytes()).hexdigest()
    (r.backup.parent / "pre-release.dump.sha256").write_text(f"{digest}  pre-release.dump\n")
    report("the backup restores to an identical copy", restore_copy(r, "rehearsal_restore") == before)
    revision = r.sql("SELECT version_num FROM alembic_version", url=r.database_url("rehearsal_restore"))
    report("at production's revision", revision == [("0001_baseline",)])
    r.admin("DROP DATABASE rehearsal_restore WITH (FORCE)")


def upgrade(r: DataRehearsal, before: dict[str, str]) -> None:
    print("-- upgrade, while the older version serves requests", flush=True)
    code, output = r.data("load")
    report("a load before the upgrade is refused", code == 1 and r.revision() == "0001_baseline", last(output))

    with psycopg.connect(r.url) as other:
        other.execute("SELECT pg_advisory_xact_lock(%s)", (0x41544F5F4D494752,))
        code, output = r.release("upgrade", "--confirm", CONFIRM)
    report("an upgrade that cannot get its lock changes nothing", code == 1 and r.revision() == "0001_baseline",
           last(output))  # fmt: skip

    with SlowNetwork(SLOW_PORT, r.port, 40):
        process = r.start("upgrade", "--confirm", CONFIRM, url=r.slow_url(), module="app.db.release")
        started = wait_until(lambda: not quiet(r))
        time.sleep(1.5)
        running_still = process.poll() is None
        process.kill()
        process.wait()
    report("an upgrade killed halfway changes nothing",
           started and running_still and wait_until(lambda: quiet(r)) and r.revision() == "0001_baseline")  # fmt: skip
    code, output = r.release("inspect")
    report("and the next inspect offers the upgrade again", code == 0 and "next: upgrade to" in output, last(output))

    clock = time.monotonic()
    code, output = r.release("upgrade", "--confirm", CONFIRM)
    report("the upgrade", code == 0, f"{last(output)}, {r.revision()}, {time.monotonic() - clock:.1f} s")
    report("no existing row or sequence changed", r.fingerprint() == before)


def failed_loads(r: DataRehearsal) -> None:
    print("-- loads that do not succeed, while the older version serves requests", flush=True)
    code, output = r.data("load", confirm="rehearsal@elsewhere.example")
    report("another confirmation is refused", code == 1 and r.historical_rows() == 0, last(output))
    code, output = r.data("check")
    report("check passes and leaves nothing", code == 0 and r.historical_rows() == 0, last(output))

    for name, stop in (("killed", signal.SIGKILL), ("interrupted with Ctrl-C", signal.SIGINT)):
        with SlowNetwork(SLOW_PORT, r.port, 4):
            process = r.start("load", *r.inputs, "--confirm", CONFIRM, url=r.slow_url())
            wait_until(lambda: not quiet(r))
            time.sleep(6)
            halfway = process.poll() is None
            process.send_signal(stop)
            output, _ = process.communicate(timeout=30)
        report(f"a load {name} halfway leaves nothing",
               halfway and wait_until(lambda: quiet(r)) and r.historical_rows() == 0, last(output))  # fmt: skip

    with SlowNetwork(SLOW_PORT, r.port, 4):
        process = r.start("load", *r.inputs, "--confirm", CONFIRM, url=r.slow_url())
        wait_until(lambda: not quiet(r))
        time.sleep(5)
        r.admin(LOADS.format("pg_terminate_backend(pid)"))
        output, _ = process.communicate(timeout=30)
    report("a load whose connection the server closes leaves nothing",
           process.returncode == 1 and r.historical_rows() == 0 and "Traceback" not in output,
           last(output))  # fmt: skip

    with SlowNetwork(SLOW_PORT, r.port, 4) as network:
        shorter = (
            "import sys, app.db.release as d, app.canonical.release as r; d.IDLE_TIMEOUT = '8s'; sys.exit(r.main())"
        )
        process = r.start("load", *r.inputs, "--confirm", CONFIRM, url=r.slow_url(), code=shorter)
        wait_until(lambda: not quiet(r))
        time.sleep(4)
        network.silent = True
        code, output = r.data("load")
        report("while a cut-off load still holds the lock, a second one is refused", code == 1, last(output))
        ended = wait_until(lambda: quiet(r), 30)
        process.kill()
        process.communicate()
    report("the server ends the cut-off load by itself", ended and r.historical_rows() == 0)


def crash(r: DataRehearsal, before: dict[str, str]) -> None:
    with SlowNetwork(SLOW_PORT, r.port, 4):
        process = r.start("load", *r.inputs, "--confirm", CONFIRM, url=r.slow_url())
        wait_until(lambda: not quiet(r))
        time.sleep(5)
        control = [str(base.PG_BIN / "pg_ctl"), "-D", str(r.directory / "data")]
        locale = {"PATH": os.environ["PATH"], "LC_ALL": "en_US.UTF-8"}
        subprocess.run([*control, "-m", "immediate", "stop"], env=locale, check=True, capture_output=True)
        output, _ = process.communicate(timeout=30)
        subprocess.run([*control, "-l", str(r.directory / "server.log"), "-w", "start"], env=locale, check=True,
                       stdout=subprocess.DEVNULL)  # fmt: skip
    report("a database server that crashes during a load recovers without it",
           process.returncode == 1 and r.historical_rows() == 0 and r.fingerprint() == before,
           last(output))  # fmt: skip


def load(r: DataRehearsal) -> None:
    size = r.size()
    clock = time.monotonic()
    code, output = r.data("load")
    report("the load", code == 0 and last(output) == "committed", f"{time.monotonic() - clock:.1f} s")
    print("     " + output.strip().replace("\n", "\n     "))
    code, output = r.data("verify")
    report("verify: the expected dataset", code == 0 and EXPECTED["dataset"] in output, last(output))
    print(f"     database: {size} bytes before, {r.size()} after")
    rows = r.historical_rows()
    code, output = r.data("load")
    report("a second load changes nothing", code == 0 and r.historical_rows() == rows, last(output))


def later_change(r: DataRehearsal) -> None:
    """A copy whose data someone changed is reported and not silently mended."""
    r.admin("DROP DATABASE IF EXISTS rehearsal_copy WITH (FORCE)")
    r.admin("CREATE DATABASE rehearsal_copy OWNER rehearsal_owner TEMPLATE rehearsal")
    copy = r.database_url("rehearsal_copy")
    r.sql("UPDATE fixture_results SET full_time_home = full_time_home + 1 WHERE id ="
          " (SELECT min(id) FROM fixture_results WHERE accepted AND full_time_home IS NOT NULL)", url=copy)  # fmt: skip
    code, output = r.data("verify", url=copy)
    report("verify notices one changed score", code == 1 and "dataset " in output, last(output))
    code, output = r.data("load", url=copy, confirm="rehearsal_copy@localhost")
    report("and a load over it is refused", code == 1, last(output))

    # Never part of a rollback: the older versions run on the new schema. It would delete the historical data.
    kept = r.fingerprint(copy)
    undo = "\n".join(
        (
            "import os; from alembic import command; from app.db import migrations, release as d",
            "db = d.Database(d.create_database_engine(d.release_settings(os.environ), pool_size=1, max_overflow=0))",
            "with db.transaction() as c: migrations.run_alembic(c, lambda x: command.downgrade(x, '0001_baseline'))",
        )
    )

    def undone() -> bool:
        process = r.start(url=copy, code=undo)
        process.communicate(timeout=60)
        tables = r.sql("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'", url=copy)
        return process.returncode == 0 and tables == [(4,)]

    report("on a copy, the revisions are not undone while they hold data", not undone())
    r.sql(f"TRUNCATE {', '.join(CANONICAL_TABLES)}", url=copy)
    report("emptied, they are, and users keep everything", undone() and r.fingerprint(copy) == kept)
    r.admin("DROP DATABASE rehearsal_copy WITH (FORCE)")


def release(r: DataRehearsal) -> None:
    before = production_state(r)
    back_up(r, before)
    token = base.v1_token(r.v1, 1)

    print("-- both versions on production's schema", flush=True)
    original = answers(r, token, r.main)
    report(
        "the older version answers", {status for status, _, _ in original.values()} <= {200, 404}, str(len(original))
    )
    report("the new version on the old schema gives the same answers", answers(r, token, BACKEND) == original)

    upgrade(r, before)
    with running(r, r.main), Visitors(token) as visitors:
        failed_loads(r)
    visitors.check("failed loads")
    before_load = r.fingerprint()
    crash(r, before_load)
    load(r)
    report("no existing row or sequence changed by any load", r.fingerprint() == before_load)
    later_change(r)

    print("-- both versions on the new schema with the historical data", flush=True)
    changed = answers(r, token, r.main)
    same = {path for path in original if original[path] == changed[path]}
    report("only the predictions that the visitors saved again differ", set(original) - same <= {"/api/predictions"},
           str(sorted(set(original) - same)))  # fmt: skip
    report("the new version gives the older version's answers", answers(r, token, BACKEND) == changed)
    for name, folder in (("new", BACKEND), ("older", r.main)):
        print(f"-- the {name} version: a whole visit", flush=True)
        r.code = folder
        r.newcomer = (f"{name.title()} Visitor", f"{name}@example.test", f"{name}-rehearsal-pw-5")
        base.journey(r)
    r.code = r.main
    status, output = r.release("inspect")
    report("the older version's release command refuses the newer schema", status == 1, last(output))
    r.code = BACKEND
    base.v1_on_the_database(r)
    code, output = r.data("verify")
    report("after all of this the dataset is still the expected one", code == 0, last(output))


def live(r: DataRehearsal) -> None:
    """Again from production's state, with visitors during the upgrade and the load themselves."""
    production_state(r)
    token = base.v1_token(r.v1, 1)
    r.sql("UPDATE predictions SET predicted_outcome = 'HOME' WHERE user_id = 1")
    with running(r, r.main):
        with Visitors(token) as during_upgrade:
            code, _ = r.release("upgrade", "--confirm", CONFIRM)
        during_upgrade.check("the upgrade")
        with Visitors(token) as during_load:
            loaded, output = r.data("load")
        during_load.check("the load")
        report("both succeed", (code, loaded) == (0, 0), last(output))


def network(r: DataRehearsal, round_trip_ms: float) -> None:
    production_state(r)
    r.release("upgrade", "--confirm", CONFIRM)
    with SlowNetwork(SLOW_PORT, r.port, round_trip_ms):
        clock = time.monotonic()
        code, output = r.data("load", url=r.slow_url())
        took = timedelta(seconds=round(time.monotonic() - clock))
        report(f"the load over {round_trip_ms:.0f} ms", code == 0, str(took))
        print("     " + output.strip().replace("\n", "\n     "))
        clock = time.monotonic()
        code, output = r.data("verify", url=r.slow_url())
        report("verify", code == 0, f"{time.monotonic() - clock:.0f} s")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("release", "live", "network"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--main", type=Path, required=True, help="backend/ of the version that production runs")
    parser.add_argument("--v1", type=Path, required=True)
    parser.add_argument("--files", type=Path, required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--round-trip-ms", type=float, default=25)
    arguments = parser.parse_args()
    inputs = ["--files", str(arguments.files), "--snapshot", str(arguments.snapshot)]
    r = DataRehearsal(arguments.directory.resolve(), arguments.v1.resolve(), arguments.main.resolve(), inputs)
    print(f"started {datetime.now(UTC):%H:%M:%S} UTC", flush=True)
    if arguments.phase == "release":
        release(r)
    elif arguments.phase == "live":
        live(r)
    else:
        network(r, arguments.round_trip_ms)
    print("all checks passed" if not base.failures else f"{len(base.failures)} failed: {base.failures}")
    return 1 if base.failures else 0


if __name__ == "__main__":
    sys.exit(main())
