"""Strict checks shared by every PostgreSQL connection the backend opens.

Used by the application's own engine (app.db.engine) and by the test database guard
(app.test_database_guard). The rules are specific to this project's local setup: TCP to the
loopback interface and PostgreSQL on port 5433. Anything missing, ambiguous or different is
refused rather than interpreted, so libpq never fills a gap from PGHOST, PGPORT, a service
file or its defaults (a Unix socket and port 5432, the unrelated EnterpriseDB server here).

Error messages never include a connection string or a value taken from it, because the
string contains a password. Each check takes the name of the setting it validates and the
exception class to raise, so the guard keeps its own messages and error type.
"""

import ipaddress
import socket
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, LiteralString, Protocol
from urllib.parse import parse_qsl, urlsplit

import psycopg
from psycopg.conninfo import conninfo_to_dict

LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")
LOCAL_PORT = "5433"
URL_PREFIXES = ("postgresql://", "postgres://")

# The only connection parameters a URL may contain. Anything else (service, options,
# target_session_attrs, ...) could change where or how libpq connects, so it is refused.
ALLOWED_PARAMETERS = frozenset(
    {"host", "hostaddr", "port", "dbname", "user", "password", "connect_timeout", "application_name", "sslmode"}
)
# The URL must set these itself, so libpq never falls back to PGHOST, PGPORT, PGDATABASE,
# PGUSER or its built-in defaults.
REQUIRED_PARAMETERS = ("host", "port", "dbname", "user")

# libpq variables that could still change the connection even when the URL sets host, port,
# database and user: a host address, a service definition (which can supply any parameter)
# and extra server options. Their mere presence is refused, because libpq uses even an
# empty value. PGHOST, PGPORT, PGDATABASE and PGUSER only fill in parameters the URL leaves
# out, which it may not, so they cannot take effect.
UNSAFE_LIBPQ_VARIABLES = ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGSYSCONFDIR", "PGOPTIONS")

# libpq variables that change how a session formats values. PostgreSQL writes timestamps inside
# JSON (json_build_object) in the session time zone and date style, and the API returns that
# text, so the backend must use the server's own settings, exactly as Express does.
SESSION_FORMAT_VARIABLES = ("PGTZ", "PGDATESTYLE", "PGCLIENTENCODING")


@dataclass(frozen=True)
class DatabaseTarget:
    """Where a validated connection URL connects. Never holds the password."""

    host: str
    hostaddr: str | None
    port: str
    dbname: str
    user: str


class Cursor(Protocol):
    def fetchone(self) -> tuple[Any, ...] | None: ...


class DatabaseSession(Protocol):
    """The part of a psycopg connection the identity checks use (a fake in unit tests)."""

    def execute(self, query: LiteralString, params: Sequence[object] | None = ..., /) -> Cursor: ...

    def close(self) -> None: ...


type Resolver = Callable[[str, int], Sequence[str]]


def resolve_host(host: str, port: int) -> list[str]:
    """The addresses libpq would try for `host` (a resolver lookup; it opens no connection)."""
    return [str(info[4][0]) for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


def is_loopback_address(value: str) -> bool:
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def reject_variables(environ: Mapping[str, str], names: Sequence[str], *, reason: str, error: type[Exception]) -> None:
    present = [name for name in names if name in environ]
    if present:
        raise error(f"These libpq environment variables are set: {', '.join(present)}. {reason}")


def _reject_ambiguous_url(url: str, name: str, error: type[Exception]) -> None:
    """Refuses URLs where libpq would silently pick one of several values."""
    try:
        parts = urlsplit(url)
    except ValueError:
        raise error(f"{name} is not a valid PostgreSQL connection URL.") from None

    if "," in parts.netloc:
        raise error(f"{name} lists more than one host. Use a single host.")

    query_keys = [key for key, _ in parse_qsl(parts.query, keep_blank_values=True)]
    repeated = sorted({key for key in query_keys if query_keys.count(key) > 1})
    if repeated:
        raise error(f"{name} sets {', '.join(repeated)} more than once.")

    userinfo, _, hostport = parts.netloc.rpartition("@")
    in_authority = set()
    if userinfo.partition(":")[0]:
        in_authority.add("user")
    if hostport.startswith("["):
        host, _, rest = hostport[1:].partition("]")
        port = rest.removeprefix(":")
    else:
        host, _, port = hostport.partition(":")
    if host:
        in_authority.add("host")
    if port:
        in_authority.add("port")
    if parts.path.strip("/"):
        in_authority.add("dbname")

    overlap = sorted(in_authority & set(query_keys))
    if overlap:
        raise error(f"{name} sets {', '.join(overlap)} both in the URL and in its query string. Set each only once.")


def parse_connection_url(
    url: str, *, name: str, purpose: str, error: type[Exception], allowed: frozenset[str] = ALLOWED_PARAMETERS
) -> dict[str, str]:
    """Returns every connection parameter libpq takes from `url`, including the password.

    `purpose` completes the refusal message for unsupported parameters ("database tests").
    `allowed` lists the parameters the URL may contain (production allows the TLS settings).
    """
    if not url.startswith(URL_PREFIXES) or url != url.strip():
        raise error(f"{name} must be a postgresql:// URL.")
    try:
        params = conninfo_to_dict(url)
    except psycopg.Error, ValueError:
        # libpq's own message can quote part of the string, so it is not passed on.
        raise error(f"{name} is not a valid PostgreSQL connection URL.") from None

    _reject_ambiguous_url(url, name, error)

    unsupported = sorted(set(params) - allowed)
    if unsupported:
        raise error(f"{name} uses connection parameters that {purpose} do not allow: {', '.join(unsupported)}.")
    return {key: str(value) for key, value in params.items()}


def check_local_target(
    params: Mapping[str, str], *, name: str, resolve: Resolver, error: type[Exception]
) -> DatabaseTarget:
    """Requires an explicit, single, loopback TCP target on the project's PostgreSQL port."""
    missing = [key for key in REQUIRED_PARAMETERS if not params.get(key)]
    if missing:
        raise error(
            f"{name} must set {', '.join(missing)} explicitly, so libpq never falls back to "
            "PGHOST, PGPORT, PGDATABASE, PGUSER or its defaults."
        )
    host, port, dbname, user = (params[key] for key in REQUIRED_PARAMETERS)
    hostaddr = params.get("hostaddr")

    if any("," in value for value in (host, port, hostaddr or "")):
        raise error(f"{name} lists more than one host or port. Use a single host.")
    if host.startswith(("/", "@")):
        raise error(f"{name} must connect over TCP to localhost, 127.0.0.1 or ::1, not through a Unix socket.")
    if host not in LOOPBACK_HOSTS:
        raise error(f"{name} must point to a database on this machine: host must be localhost, 127.0.0.1 or ::1.")
    if hostaddr is not None and not is_loopback_address(hostaddr):
        raise error(f"{name} sets hostaddr to an address that is not a loopback address.")
    if port != LOCAL_PORT:
        raise error(f"{name} must use port {LOCAL_PORT}, the project's PostgreSQL server.")

    if hostaddr is None:
        # libpq connects to whatever the name resolves to, so every address must be loopback.
        try:
            addresses = resolve(host, int(port))
        except OSError:
            raise error(f"The {name} host could not be resolved.") from None
        if not addresses or not all(is_loopback_address(address) for address in addresses):
            raise error(f"The {name} host does not resolve only to loopback addresses.")

    return DatabaseTarget(host=host, hostaddr=hostaddr, port=port, dbname=dbname, user=user)


IDENTITY_QUERY: LiteralString = (
    "SELECT current_database(), current_user, session_user, host(inet_server_addr()), inet_server_port(), "
    "current_setting('is_superuser')"
)


def verify_identity(
    session: DatabaseSession, *, database: str, role: str, refusal: str, error: type[Exception]
) -> None:
    """Confirms over the live connection which database, role and server it reached.

    `refusal` starts every message, for example "Refusing test database setup".
    """
    row = session.execute(IDENTITY_QUERY).fetchone()
    if row is None:
        raise error(f"{refusal}: the connection's identity could not be read.")
    current_database, current_user, session_user, server_address, server_port, is_superuser = row

    if current_database != database:
        raise error(f"{refusal}: connected to a database other than {database}.")
    if current_user != role or session_user != role:
        raise error(f"{refusal}: connected as a role other than {role}.")
    if is_superuser != "off":
        raise error(f"{refusal}: the connection has superuser privileges.")
    # inet_server_addr() is NULL for Unix socket connections.
    if server_address is None or not is_loopback_address(str(server_address)):
        raise error(f"{refusal}: not connected over TCP to a loopback address.")
    if str(server_port) != LOCAL_PORT:
        raise error(f"{refusal}: not connected to port {LOCAL_PORT}.")


# The project's roles may only use their own database: no superuser or administrative
# attributes, and no membership in another role (whose privileges they could inherit or assume).
ROLE_PRIVILEGES_QUERY: LiteralString = (
    "SELECT r.rolsuper, r.rolcreaterole, r.rolcreatedb, r.rolreplication, r.rolbypassrls, "
    "(SELECT count(*) FROM pg_auth_members m WHERE m.member = r.oid) "
    "FROM pg_roles r WHERE r.rolname = current_user"
)
EXPECTED_ROLE_PRIVILEGES = (False, False, False, False, False, 0)


def verify_role_privileges(session: DatabaseSession, *, refusal: str, error: type[Exception]) -> None:
    row = session.execute(ROLE_PRIVILEGES_QUERY).fetchone()
    if row != EXPECTED_ROLE_PRIVILEGES:
        raise error(
            f"{refusal}: the role has administrative privileges or belongs to another role. "
            "It must be an ordinary role limited to its own database."
        )
