"""The V2 release, rehearsed end to end on the disposable TLS server with synthetic data.

    PYTHONPATH=. uv run --locked python tests/release_rehearsal/rehearse_release.py <phase> <dir> --v1 <v1-copy>

<dir> is the disposable server's directory (disposable_server.sh); <v1-copy> is a clean copy of
v1.0.0's server/ and database/ (`git archive v1.0.0 server database`, with server/node_modules
linked), which has no .env, so no real credential is ever loaded. Phases, in order:

prepare   V1's state: schema.sql, 380 synthetic matches as V1 caches them (stale), users whose
          hashes V1's bcryptjs made, V1 predictions. Backup with pg_dump (custom format,
          sha256), verified by restoring it into a second database and comparing every row.
          Then the release command: inspect, adopt, inspect.
journey   Starts the API exactly as render.yaml does (serve_production.py) and checks the
          release-critical behaviour over HTTP, with timings and resource use (C1, C2).
rollback  V1 again on the adopted database: its build step (schema.sql) and Express itself,
          reading what V2 wrote and writing for V2 to read; then V2 once more; then recovery
          from the backup and the undoing of the adoption, on copies.

No request leaves this machine: the football provider is https://localhost:9 (nothing listens),
and the only servers are the rehearsal PostgreSQL, the API and Express on 127.0.0.1.
"""

import argparse
import hashlib
import json
import os
import signal
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2
import psycopg
from serve_production import JWT_SECRET, production_environment, start_command

from app.db.migrations import head_revision

# The existing tables' sequences: later revisions add their own, which are not data being kept.
APPLICATION_SEQUENCES = (
    "SELECT sequencename, last_value FROM pg_sequences"
    " WHERE sequencename IN ('users_id_seq', 'matches_id_seq', 'predictions_id_seq') ORDER BY 1"
)

BACKEND = Path(__file__).resolve().parents[2]
PG_BIN = Path("/opt/homebrew/opt/postgresql@18/bin")
API_PORT = 8010
EXPRESS_PORT = 4010
ORIGIN = "http://localhost:5173"
# Synthetic V1 accounts; their hashes are made by V1's bcryptjs (cost 12) in `prepare`.
V1_USERS = (
    ("Alice Rehearsal", "alice@example.test", "alice-rehearsal-pw-1"),
    ("Bob Rehearsal", "bob@example.test", "bob-rehearsal-pw-2"),
)
APPLICATION_SESSIONS = (
    "SELECT {} FROM pg_stat_activity WHERE datname = 'rehearsal' AND application_name = 'against-the-odds-backend'"
)
failures: list[str] = []


def report(name: str, passed: bool, detail: str = "") -> None:
    print(f"{'ok  ' if passed else 'FAIL'} {name}" + (f": {detail}" if detail else ""), flush=True)
    if not passed:
        failures.append(name)


def values(directory: Path) -> dict[str, str]:
    result = {}
    for line in (directory / "rehearsal.env").read_text().splitlines():
        name, _, value = line.partition("=")
        result[name] = value
    if result["REHEARSAL_PORT"] in {"5432", "5433"}:
        raise SystemExit("refusing: not the rehearsal server")
    return result


def node_binary() -> str:
    candidates = sorted(
        Path.home().glob(".nvm/versions/node/v26.*/bin/node"),
        key=lambda p: [int(x) for x in p.parts[-3][1:].split(".")],
    )
    if not candidates:
        raise SystemExit("Node 26 (nvm) is needed for the V1 steps")
    return str(candidates[-1])


def v1_script(v1: Path, source: str, *arguments: str) -> Any:
    """Runs ES module code inside the V1 copy (its bcryptjs, jsonwebtoken) and returns its JSON."""
    result = subprocess.run(
        [node_binary(), "--input-type=module", "-e", source, "--", *arguments],
        cwd=v1 / "server",
        env={"PATH": os.environ["PATH"], "NODE_ENV": "production"},
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return json.loads(result.stdout)


def v1_hashes(v1: Path) -> list[str]:
    source = (
        "import bcrypt from 'bcryptjs'; const pw = process.argv.slice(1);"
        " console.log(JSON.stringify(await Promise.all(pw.map((p) => bcrypt.hash(p, 12)))));"
    )
    return list(v1_script(v1, source, *(password for _, _, password in V1_USERS)))


def v1_token(v1: Path, user_id: int) -> str:
    source = (
        "import jwt from 'jsonwebtoken'; const [secret, sub] = process.argv.slice(1);"
        " console.log(JSON.stringify(jwt.sign({ sub }, secret, { expiresIn: '7d' })));"
    )
    return str(v1_script(v1, source, JWT_SECRET, str(user_id)))


class Rehearsal:
    def __init__(self, directory: Path, v1: Path) -> None:
        self.directory = directory
        self.v1 = v1
        env = values(directory)
        self.url = env["REHEARSAL_DATABASE_URL"]
        self.admin_url = env["REHEARSAL_ADMIN_URL"]
        self.backup = directory / "backup" / "pre-release.dump"
        self.code = BACKEND  # the version of the application that runs
        self.settings: dict[str, str] = {}  # in place of serve_production's
        self.newcomer = ("Dana Rehearsal", "dana@example.test", "dana-rehearsal-pw-4")  # registers in `journey`

    def sql(self, statement: str, params: Sequence[Any] = (), *, url: str | None = None) -> list[tuple[Any, ...]]:
        with psycopg.connect(url or self.url, autocommit=True) as connection:
            cursor = connection.execute(statement.encode() if not params else statement, params)
            return cursor.fetchall() if cursor.description else []

    def admin(self, statement: str) -> list[tuple[Any, ...]]:
        return self.sql(statement, url=self.admin_url)

    def database_url(self, name: str) -> str:
        return self.url.replace("/rehearsal?", f"/{name}?")

    def fingerprint(self, url: str | None = None) -> dict[str, str]:
        result = {}
        for table in ("users", "matches", "predictions"):
            rows = self.sql(
                f"SELECT count(*), md5(coalesce(string_agg(t::text, '|' ORDER BY id), '')) FROM {table} t",  # noqa: S608
                url=url,
            )
            result[table] = f"{rows[0][0]} rows, md5 {rows[0][1][:12]}"
        sequences = self.sql(APPLICATION_SEQUENCES, url=url)
        result["sequences"] = ", ".join(f"{name}={value}" for name, value in sequences)
        return result

    def release(self, *arguments: str) -> tuple[int, str]:
        environ = {
            "PATH": os.environ["PATH"],
            "HOME": os.environ.get("HOME", ""),
            "APP_ENV": "production",
            "DATABASE_URL": self.url,
        }
        result = subprocess.run(
            [sys.executable, "-m", "app.db.release", *arguments],
            cwd=self.code,
            env=environ,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        return result.returncode, result.stdout + result.stderr

    def libpq_environment(self, url: str) -> dict[str, str]:
        # pg_dump and pg_restore take the URL as their dbname argument; nothing else from the shell.
        return {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "")}


# ---- prepare ----


def seed(r: Rehearsal) -> None:
    from app.football.dev_fixtures import generate_development_season

    hashes = v1_hashes(r.v1)
    for (name, email, _), password_hash in zip(V1_USERS, hashes, strict=True):
        r.sql("INSERT INTO users (name, email, password_hash) VALUES (%s, %s, %s)", (name, email, password_hash))
    # The API uses the real clock: with a fixed one, "upcoming" matches would sooner or later be locked.
    season = generate_development_season(2026, now=datetime.now(UTC))
    with psycopg.connect(r.url) as connection:
        for match in season:
            connection.execute(
                "INSERT INTO matches (provider, external_match_id, league_id, season, competition, round, venue,"
                " home_team_id, home_team, away_team_id, away_team, kickoff_at, status, home_score, away_score)"
                " VALUES ('football-data', %s, 2021, 2026, 'Premier League', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    match["externalMatchId"],
                    match.get("round"),
                    match.get("venue"),
                    match["homeTeamId"],
                    match["homeTeam"],
                    match["awayTeamId"],
                    match["awayTeam"],
                    match["kickoffAt"],
                    match["status"],
                    match.get("homeScore"),
                    match.get("awayScore"),
                ),
            )
        # The cache is stale, as after V1's last sync: V2 will try the provider and fall back.
        connection.execute("UPDATE matches SET updated_at = now() - interval '3 hours'")
    upcoming = r.sql("SELECT id FROM matches WHERE status IN ('NS', 'TBD') ORDER BY kickoff_at, id LIMIT 2")
    finished = r.sql("SELECT id FROM matches WHERE status = 'FT' ORDER BY kickoff_at, id LIMIT 1")
    for match_id, outcome in ((upcoming[0][0], "HOME"), (upcoming[1][0], "DRAW"), (finished[0][0], "AWAY")):
        r.sql("INSERT INTO predictions (user_id, match_id, predicted_outcome) VALUES (1, %s, %s)", (match_id, outcome))


def prepare(r: Rehearsal) -> None:
    print("-- prepare: V1 state, backup, adoption", flush=True)
    for name in ("rehearsal", "rehearsal_restore"):
        r.admin(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    r.admin("CREATE DATABASE rehearsal OWNER rehearsal_owner")
    r.sql((r.v1 / "database" / "schema.sql").read_text())
    seed(r)
    before = r.fingerprint()
    print(f"     V1 state: {before}")

    r.backup.parent.mkdir(mode=0o700, exist_ok=True)
    started = time.monotonic()
    subprocess.run(
        [str(PG_BIN / "pg_dump"), "--format=custom", "--no-owner", "--no-privileges", f"--file={r.backup}", r.url],
        env=r.libpq_environment(r.url),
        check=True,
        timeout=300,
    )
    os.chmod(r.backup, 0o600)
    digest = hashlib.sha256(r.backup.read_bytes()).hexdigest()
    (r.backup.parent / "pre-release.dump.sha256").write_text(f"{digest}  pre-release.dump\n")
    report(
        "backup written (pg_dump, custom format)",
        r.backup.stat().st_size > 0,
        f"{r.backup.stat().st_size} bytes in {time.monotonic() - started:.2f} s, sha256 {digest[:16]}",
    )
    listing = subprocess.run(
        [str(PG_BIN / "pg_restore"), "--list", str(r.backup)], capture_output=True, text=True, check=True
    ).stdout
    report(
        "backup lists the three tables' data",
        all(f"TABLE DATA public {t}" in listing for t in ("users", "matches", "predictions")),
    )
    restored = restore_copy(r, "rehearsal_restore")
    report("backup restores to an identical copy", restored == before)

    code, output = r.release("inspect")
    report(
        "release inspect: unmanaged, no differences",
        code == 0 and "schema: unmanaged" in output and "difference" not in output,
    )
    print("     " + output.strip().replace("\n", "\n     "))
    confirm = "rehearsal@localhost"
    code, output = r.release("adopt", "--confirm", confirm)
    report("release adopt", code == 0 and "committed" in output, output.strip().splitlines()[-1])
    report("adoption changed no row or sequence", r.fingerprint() == before)
    code, output = r.release("inspect")
    report("release inspect: managed at the latest revision", code == 0 and f"managed at {head_revision()}" in output)


def restore_copy(r: Rehearsal, name: str) -> dict[str, str]:
    r.admin(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
    r.admin(f"CREATE DATABASE {name} OWNER rehearsal_owner")
    target = r.database_url(name)
    digest = hashlib.sha256(r.backup.read_bytes()).hexdigest()
    expected = (r.backup.parent / "pre-release.dump.sha256").read_text().split()[0]
    report(f"backup checksum verified before restoring into {name}", digest == expected)
    subprocess.run(
        [
            str(PG_BIN / "pg_restore"),
            "--no-owner",
            "--no-privileges",
            "--exit-on-error",
            f"--dbname={target}",
            str(r.backup),
        ],
        env=r.libpq_environment(target),
        check=True,
        timeout=300,
    )
    return r.fingerprint(target)


# ---- journey ----


@contextmanager
def api_server(r: Rehearsal) -> Iterator[tuple[subprocess.Popen[bytes], float]]:
    started = time.monotonic()
    process = subprocess.Popen(
        start_command(API_PORT),
        cwd=r.code,
        env=production_environment(r.directory, API_PORT) | r.settings,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    log: list[bytes] = []
    reader = threading.Thread(target=lambda: log.extend(iter(process.stdout.readline, b"")), daemon=True)  # type: ignore[union-attr]
    reader.start()
    try:
        ready = wait_until_healthy(f"http://127.0.0.1:{API_PORT}", process)
        yield process, ready - started
    finally:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(15)
        except subprocess.TimeoutExpired:
            process.kill()
        reader.join(5)
        text = b"".join(log).decode(errors="replace")
        r.last_api_log = text  # type: ignore[attr-defined]


def wait_until_healthy(base: str, process: subprocess.Popen[bytes], timeout: float = 60) -> float:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise SystemExit("the server exited during startup")
        try:
            if httpx2.get(f"{base}/api/health", timeout=2).status_code == 200:
                return time.monotonic()
        except httpx2.HTTPError:
            pass
        time.sleep(0.05)
    raise SystemExit("the server did not become healthy")


def server_pid(pid: int) -> int:
    """The Python process: `uv run` starts uvicorn as its child (Render runs the same command)."""
    output = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True, check=False).stdout  # noqa: S607
    children = [int(line) for line in output.split()]
    return children[0] if children else pid


def rss_mb(pid: int) -> float:
    total = 0
    for each in {pid, server_pid(pid)}:
        output = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(each)],  # noqa: S607 - the system's ps
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        total += int(output.strip())
    return total / 1024


def rss_mb_single(pid: int) -> float:
    output = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, check=True).stdout  # noqa: S607
    return int(output.strip()) / 1024


def cpu_percent(pid: int) -> float:
    output = subprocess.run(
        ["ps", "-o", "%cpu=", "-p", str(server_pid(pid))],  # noqa: S607 - the system's ps
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return float(output.strip())


def connections(r: Rehearsal) -> int:
    rows = r.admin(APPLICATION_SESSIONS.format("count(*)"))
    return int(rows[0][0])


def timed(call: Callable[[], httpx2.Response], count: int) -> tuple[float, float, set[int]]:
    durations, statuses = [], set()
    for _ in range(count):
        started = time.perf_counter()
        response = call()
        durations.append((time.perf_counter() - started) * 1000)
        statuses.add(response.status_code)
    quantiles = statistics.quantiles(durations, n=20)
    return statistics.median(durations), quantiles[18], statuses


def journey(r: Rehearsal) -> None:
    print("-- journey: V2 started as on Render (APP_ENV=production)", flush=True)
    base = f"http://127.0.0.1:{API_PORT}"
    with api_server(r) as (process, startup), httpx2.Client(base_url=base, timeout=30) as http:
        report("startup to first healthy response", startup < 30, f"{startup:.2f} s")
        idle_rss = rss_mb(process.pid)
        python_alone = rss_mb_single(server_pid(process.pid))
        print(f"     memory after startup: {idle_rss:.0f} MB RSS (uv and Python; Python alone {python_alone:.0f} MB)")

        health = http.get("/api/health")
        body = health.json()["data"]
        report("health: ok, database ok", (body["status"], body["database"]) == ("ok", "ok"))
        headers = health.headers
        report("no Server header", "server" not in headers)
        report(
            "security headers present",
            all(
                h in headers
                for h in (
                    "content-security-policy",
                    "strict-transport-security",
                    "x-content-type-options",
                    "x-frame-options",
                )
            ),
        )
        report("docs disabled", all(http.get(path).status_code == 404 for path in ("/docs", "/redoc", "/openapi.json")))
        cors = http.get("/api/health", headers={"Origin": ORIGIN}).headers.get("access-control-allow-origin")
        stranger = http.get("/api/health", headers={"Origin": "https://elsewhere.example"}).headers.get(
            "access-control-allow-origin"
        )
        report("CORS: the client origin only", (cors, stranger) == (ORIGIN, None))

        started = time.perf_counter()
        login = http.post("/api/auth/login", json={"email": V1_USERS[0][1], "password": V1_USERS[0][2]})
        login_ms = (time.perf_counter() - started) * 1000
        report("existing V1 user logs in (bcryptjs hash)", login.status_code == 200, f"{login_ms:.0f} ms")
        report("login sends rate limit headers", "ratelimit" in login.headers)
        alice = login.json()["data"]["token"]
        wrong = http.post("/api/auth/login", json={"email": V1_USERS[0][1], "password": "not-the-password"})
        report("wrong password refused", wrong.status_code == 401)
        v1_token_for_bob = v1_token(r.v1, 2)
        me = http.get("/api/auth/me", headers={"Authorization": f"Bearer {v1_token_for_bob}"})
        report(
            "a token signed by V1 (jsonwebtoken) is accepted",
            me.status_code == 200 and me.json()["data"]["user"]["email"] == V1_USERS[1][1],
        )

        register = http.post(
            "/api/auth/register",
            json=dict(zip(("name", "email", "password"), r.newcomer, strict=True)),
        )
        report("registration", register.status_code == 201)
        dana = register.json()["data"]["token"]
        (r.directory / "v2_token.txt").write_text(dana)

        listing = http.get("/api/matches")
        data = listing.json()
        report("matches: 380 from the cache", listing.status_code == 200 and len(data["data"]) == 380)
        warning = data.get("meta", {}).get("warning", "")
        report(
            "provider failure: stale data with a warning",
            data.get("meta", {}).get("stale") is True and "Showing the last saved data" in warning,
            warning,
        )
        upcoming = http.get("/api/matches", params={"status": "upcoming"}).json()["data"]
        finished = http.get("/api/matches", params={"status": "finished"}).json()["data"]
        target = upcoming[5]["id"]
        report("match details", http.get(f"/api/matches/{target}").status_code == 200)
        analysis = http.get(f"/api/matches/{target}/analysis")
        report(
            "analysis of the match",
            analysis.status_code == 200 and {"match", "analysis"} <= set(analysis.json()["data"]),
        )

        as_dana = {"Authorization": f"Bearer {dana}"}
        created = http.post(
            "/api/predictions",
            json={"matchId": target, "predictedOutcome": "HOME", "predictedHomeScore": 2, "predictedAwayScore": 1},
            headers=as_dana,
        )
        report("create a prediction", created.status_code == 201)
        prediction_id = created.json()["data"]["id"]
        updated = http.put(
            f"/api/predictions/{prediction_id}",
            json={"predictedOutcome": "AWAY", "predictedHomeScore": 0, "predictedAwayScore": 1},
            headers=as_dana,
        )
        report("update it", updated.status_code == 200 and updated.json()["data"]["predictedOutcome"] == "AWAY")
        locked = http.post(
            "/api/predictions", json={"matchId": finished[0]["id"], "predictedOutcome": "HOME"}, headers=as_dana
        )
        report("a finished match is locked", locked.status_code == 409)
        alice_predictions = http.get("/api/predictions", headers={"Authorization": f"Bearer {alice}"}).json()["data"]
        report("V1 predictions are listed for their owner", len(alice_predictions) == 3)
        foreign = alice_predictions[0]["id"]
        as_dana_put = http.put(f"/api/predictions/{foreign}", json={"predictedOutcome": "HOME"}, headers=as_dana)
        as_dana_delete = http.delete(f"/api/predictions/{foreign}", headers=as_dana)
        report(
            "ownership: another user's prediction cannot be changed or deleted (403)",
            [as_dana_put.status_code, as_dana_delete.status_code] == [403, 403],
        )
        report(
            "and it is not in the other user's list",
            all(item["id"] != foreign for item in http.get("/api/predictions", headers=as_dana).json()["data"]),
        )
        report("no token: 401", http.get("/api/predictions").status_code == 401)
        throwaway = http.post(
            "/api/predictions", json={"matchId": upcoming[6]["id"], "predictedOutcome": "DRAW"}, headers=as_dana
        ).json()["data"]["id"]
        report(
            "delete own prediction", http.delete(f"/api/predictions/{throwaway}", headers=as_dana).status_code == 204
        )
        remaining = [item["id"] for item in http.get("/api/predictions", headers=as_dana).json()["data"]]
        report("then it is gone", remaining == [prediction_id], str(remaining))

        print("-- measurements (local machine; not a promise for Render's 0.1 CPU)", flush=True)
        for name, call in (
            ("health", lambda: http.get("/api/health")),
            ("matches", lambda: http.get("/api/matches")),
            ("analysis", lambda: http.get(f"/api/matches/{target}/analysis")),
            ("predictions", lambda: http.get("/api/predictions", headers=as_dana)),
        ):
            median, p95, statuses = timed(call, 50)
            report(f"latency {name} (50 sequential)", statuses == {200}, f"median {median:.1f} ms, p95 {p95:.1f} ms")
        peak = [0]

        def watch() -> None:
            while not done.is_set():
                peak[0] = max(peak[0], connections(r))
                time.sleep(0.02)

        done = threading.Event()
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        for name, call, count in (
            ("analyses", lambda: httpx2.get(f"{base}/api/matches/{target}/analysis", timeout=60), 50),
            ("listings", lambda: httpx2.get(f"{base}/api/matches", timeout=60), 50),
            (
                "logins (bcrypt cost 12)",
                lambda: httpx2.post(
                    f"{base}/api/auth/login", json={"email": V1_USERS[1][1], "password": V1_USERS[1][2]}, timeout=120
                ),
                10,
            ),
        ):
            started = time.perf_counter()
            with ThreadPoolExecutor(count) as pool:
                codes = [response.status_code for response in pool.map(lambda _, request=call: request(), range(count))]
            report(f"{count} simultaneous {name}", set(codes) == {200}, f"{time.perf_counter() - started:.2f} s in all")
        done.set()
        watcher.join()
        report("database connections stay within the pool (5 + 5)", 0 < peak[0] <= 10, f"peak {peak[0]}")
        print(f"     memory after load: {rss_mb(process.pid):.0f} MB RSS")
        time.sleep(5)
        print(f"     idle CPU after 5 s: {cpu_percent(process.pid):.1f} % (ps average since start)")

        r.admin(APPLICATION_SESSIONS.format("pg_terminate_backend(pid)"))
        recovered = [http.get("/api/matches").status_code, http.get("/api/health").json()["data"]["database"]]
        report(
            "recovers after the database closed every connection (as a Neon suspend does)",
            recovered == [200, "ok"],
            str(recovered),
        )
    log = getattr(r, "last_api_log", "")
    report(
        "server log has no credential or token",
        "rehearsal_owner:" not in log and dana not in log and JWT_SECRET not in log and "Traceback" not in log,
    )
    print("     server log lines: " + str(len(log.splitlines())))
    for line in log.splitlines()[:12]:
        print(f"     | {line}")


# ---- rollback ----


@contextmanager
def express_server(r: Rehearsal) -> Iterator[None]:
    environ = {
        "PATH": os.environ["PATH"],
        "NODE_ENV": "production",
        "PORT": str(EXPRESS_PORT),
        "DATABASE_URL": r.url,
        "NODE_EXTRA_CA_CERTS": str(r.directory / "ca.crt"),
        "JWT_SECRET": JWT_SECRET,
        "CLIENT_ORIGIN": ORIGIN,
        "FOOTBALL_PROVIDER": "football-data",
        "FOOTBALL_DATA_ORG_TOKEN": "",
        "FOOTBALL_DATA_ORG_BASE_URL": "https://localhost:9/v4",
        "FOOTBALL_SEASON": "2026",
        "LOCK_STARTED_MATCHES": "true",
    }
    process = subprocess.Popen(
        [node_binary(), "src/server.js"],
        cwd=r.v1 / "server",
        env=environ,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        wait_until_healthy(f"http://127.0.0.1:{EXPRESS_PORT}", process)
        yield
    finally:
        process.send_signal(signal.SIGTERM)
        process.wait(15)


def v1_on_the_database(r: Rehearsal) -> None:
    print("-- rollback: V1 build step and Express on the adopted database", flush=True)
    environ = {
        "PATH": os.environ["PATH"],
        "NODE_ENV": "production",
        "DATABASE_URL": r.url,
        "NODE_EXTRA_CA_CERTS": str(r.directory / "ca.crt"),
        "JWT_SECRET": JWT_SECRET,
    }
    before = r.fingerprint()
    build = subprocess.run(
        [node_binary(), "scripts/initDb.js"],
        cwd=r.v1 / "server",
        env=environ,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    report("V1 build step (npm run db:init: schema.sql) succeeds", build.returncode == 0, build.stdout.strip())
    report("and changes no data", r.fingerprint() == before)
    code, output = r.release("inspect")
    report(
        "the database is still managed at the latest revision", code == 0 and f"managed at {head_revision()}" in output
    )

    base = f"http://127.0.0.1:{EXPRESS_PORT}"
    dana_v2_token = (r.directory / "v2_token.txt").read_text()
    with express_server(r), httpx2.Client(base_url=base, timeout=60) as http:
        health = http.get("/api/health").json()["data"]
        report("V1 health ok on the adopted database", (health["status"], health["database"]) == ("ok", "ok"))
        login = http.post("/api/auth/login", json=dict(zip(("email", "password"), r.newcomer[1:], strict=True)))
        report("a user registered by V2 logs in to V1 (bcrypt hash from Python)", login.status_code == 200)
        mine = http.get("/api/predictions", headers={"Authorization": f"Bearer {dana_v2_token}"})
        report(
            "V1 accepts V2's token and shows V2's predictions",
            mine.status_code == 200 and len(mine.json()["data"]) == 1,
        )
        upcoming = http.get("/api/matches", params={"status": "upcoming"}).json()["data"]
        created = http.post(
            "/api/predictions",
            json={"matchId": upcoming[10]["id"], "predictedOutcome": "DRAW"},
            headers={"Authorization": f"Bearer {dana_v2_token}"},
        )
        report("V1 writes a prediction during the rollback", created.status_code == 201)

    print("-- forward again: V2 reads what V1 wrote", flush=True)
    with api_server(r), httpx2.Client(base_url=f"http://127.0.0.1:{API_PORT}", timeout=30) as http:
        listed = http.get("/api/predictions", headers={"Authorization": f"Bearer {dana_v2_token}"}).json()["data"]
        report("V2 lists both predictions (one from V2, one from V1)", len(listed) == 2)


def rollback(r: Rehearsal) -> None:
    v1_on_the_database(r)
    print("-- recovery from the backup (on a copy)", flush=True)
    restored = restore_copy(r, "rehearsal_restore")
    report(
        "the restored copy has the pre-release rows (no V2 users)",
        restored["users"].startswith("2 rows"),
        restored["users"],
    )
    copy_url = r.database_url("rehearsal_restore")
    report(
        "the restored copy is unmanaged again (V1's schema)",
        r.sql("SELECT to_regclass('public.alembic_version') IS NULL", url=copy_url) == [(True,)],
    )
    r.admin("DROP DATABASE IF EXISTS rehearsal_undo WITH (FORCE)")
    r.admin("CREATE DATABASE rehearsal_undo OWNER rehearsal_owner TEMPLATE rehearsal")
    undo_url = r.database_url("rehearsal_undo")
    kept = r.fingerprint(undo_url)
    r.sql("DROP TABLE alembic_version", url=undo_url)
    report("undoing the adoption (DROP TABLE alembic_version) keeps every row", r.fingerprint(undo_url) == kept)
    for name in ("rehearsal_restore", "rehearsal_undo"):
        r.admin(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("prepare", "journey", "rollback", "all"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--v1", type=Path, required=True)
    arguments = parser.parse_args()
    r = Rehearsal(arguments.directory, arguments.v1)
    phases = {"prepare": [prepare], "journey": [journey], "rollback": [rollback], "all": [prepare, journey, rollback]}
    for phase in phases[arguments.phase]:
        phase(r)
    print("all checks passed" if not failures else f"{len(failures)} failed: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
