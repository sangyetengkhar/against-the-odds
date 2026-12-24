"""Rehearses the production database connection rules against the disposable TLS server.

    APP_ENV=production uv run --locked python tests/release_rehearsal/check_tls.py <dir>

<dir> is the directory given to disposable_server.sh (its rehearsal.env holds the synthetic
URLs). Prints one line per check, never a URL or password. Exits non-zero if any check fails.

What it shows, with a real libpq 18 connection:
1. the production engine connects with sslmode=verify-full and the rehearsal CA, and every new
   connection passes the production identity and TLS check;
2. the system certificates do not trust the rehearsal CA, through libpq's own "system" and through
   the bundle file production resolves it to: verification really runs (Neon's certificates chain
   to ISRG roots, which system bundles do trust);
3. libpq's verify-full checks the host name (the certificate names only localhost);
4. sslmode=require connects without verifying anything, which is why production refuses it;
5. the server refuses connections without TLS;
6. a wrong password fails with a message that contains no credential.
"""

import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import psycopg
from pydantic import SecretStr
from sqlalchemy import text

from app.config import Settings
from app.db.engine import Database, DatabaseConfigurationError, create_database_engine

failures: list[str] = []


def report(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name}{': ' + detail if detail else ''}")
    if not ok:
        failures.append(name)


def read_env(directory: Path) -> dict[str, str]:
    lines = (directory / "rehearsal.env").read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line)


def with_query(url: str, **changes: str | None) -> str:
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    for key, value in changes.items():
        if value is None:
            query.pop(key, None)
        else:
            query[key] = value
    return urlunsplit(parts._replace(query=urlencode(query)))


def with_host(url: str, host: str) -> str:
    parts = urlsplit(url)
    userinfo, _, hostport = parts.netloc.rpartition("@")
    port = hostport.rpartition(":")[2]
    return urlunsplit(parts._replace(netloc=f"{userinfo}@{host}:{port}"))


def settings_for(url: str) -> Settings:
    return Settings(
        _env_file=None,
        app_env="production",
        test_database_url=None,
        database_url=SecretStr(url),
        jwt_secret=SecretStr("synthetic-jwt-secret-for-the-release-rehearsal"),
        client_origin="https://againsttheodds.vercel.app",
        trusted_proxy_hops=1,
    )


def raw_error(url: str) -> str | None:
    """Connects with psycopg directly (bypassing the production rules); returns the error's kind."""
    try:
        with psycopg.connect(url, connect_timeout=5) as connection:
            connection.execute("SELECT 1")
    except psycopg.OperationalError as error:
        message = str(error)
        for marker in ("certificate verify failed", "does not match host name", "no pg_hba.conf entry", "password"):
            if marker in message:
                return marker
        return "other OperationalError"
    return None


def main(directory: Path) -> int:
    env = read_env(directory)
    url = env["REHEARSAL_DATABASE_URL"]

    database = Database(create_database_engine(settings_for(url)))
    try:
        with database.connect() as connection:
            row = connection.execute(
                text("SELECT current_database(), current_user, current_setting('server_version_num')")
            ).one()
            tls = connection.connection.dbapi_connection.pgconn.ssl_in_use  # type: ignore[union-attr]
            zone = connection.execute(text("SHOW TimeZone")).scalar_one()
        report("1. production engine connects with verify-full", row[0] == "rehearsal" and tls, f"TLS {tls}")
        print(f"     server_version_num {row[2]}, session TimeZone {zone} (server default, never set by the app)")
        report("1. the pool hands the connection back", database.engine.pool.checkedout() == 0)  # type: ignore[attr-defined]
    finally:
        database.dispose()

    system_store = with_query(url, sslrootcert="system")
    report("2. sslrootcert=system rejects the rehearsal CA", raw_error(system_store) == "certificate verify failed")
    database = Database(create_database_engine(settings_for(system_store)))
    try:
        with database.connect() as connection:
            connection.execute(text("SELECT 1"))
        report("2. production with the system bundle rejects the rehearsal CA", False)
    except Exception as error:
        rejected = "certificate verify failed" in str(error)
        report("2. production with the system bundle rejects the rehearsal CA", rejected)
    finally:
        database.dispose()

    by_address = with_host(url, "127.0.0.1")
    report("3. verify-full checks the host name", raw_error(by_address) == "does not match host name")
    try:
        create_database_engine(settings_for(by_address))
        report("3. production refuses an IP address host", False)
    except DatabaseConfigurationError:
        report("3. production refuses an IP address host", True)

    unverified = with_query(url, sslmode="require", sslrootcert=None)
    report("4. sslmode=require connects without verifying", raw_error(unverified) is None)
    try:
        create_database_engine(settings_for(unverified))
        report("4. production refuses sslmode=require", False)
    except DatabaseConfigurationError:
        report("4. production refuses sslmode=require", True)

    plain = with_query(url, sslmode="disable", sslrootcert=None)
    report("5. the server refuses connections without TLS", raw_error(plain) == "no pg_hba.conf entry")

    parts = urlsplit(url)
    wrong = urlunsplit(parts._replace(netloc=parts.netloc.replace(":" + (parts.password or ""), ":wrong-password")))
    database = Database(create_database_engine(settings_for(wrong)))
    try:
        with database.connect() as connection:
            connection.execute(text("SELECT 1"))
        report("6. a wrong password is refused", False)
    except Exception as error:
        shown = repr(error) + str(error)
        clean = (parts.password or "") not in shown and "wrong-password" not in shown
        report("6. a wrong password is refused without showing a credential", clean, type(error).__name__)
    finally:
        database.dispose()

    print(f"{len(failures)} failed" if failures else "all checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
