"""Rules for the production database connection (Neon).

Production connects with DATABASE_URL only. The rules keep it separate from this project's local
development and test databases and require a verified TLS connection:

- APP_ENV=production never reads TEST_DATABASE_URL, and refuses to start while it is set (it
  would mean test settings leaked into production).
- The URL names its host, database, role and password itself. The port defaults to 5432
  explicitly, so libpq never takes it from PGPORT. Neon's hosts are names, never IP addresses:
  hostname verification needs a name. Unix sockets are refused.
- The local development and test databases and roles are refused by name, and so are the two
  local PostgreSQL servers on this machine (loopback ports 5432 and 5433).
- sslmode must be verify-full: libpq checks the certificate chain and that the certificate
  names the host. That is what Neon recommends and what Express does (node-postgres with
  rejectUnauthorized: true checks both). Neon's own connection strings say sslmode=require,
  which encrypts but verifies nothing, so they must be changed before use.
- sslrootcert defaults to the operating system's trusted certificates. libpq 16+ (psycopg's
  binary package ships libpq 18) understands sslrootcert=system, but in that package it looks
  in the OpenSSL directory the wheel was built with (/usr/lib/psycopg-openssl on macOS), which
  does not exist, so "system" would find no certificates and every connection would fail. The
  application therefore resolves "system" (or a missing sslrootcert) to the system's CA bundle
  file itself: Python's default CA file if it exists, else the usual bundle locations
  (/etc/ssl/certs/ca-certificates.crt on Debian and Ubuntu, as on Render). An explicit absolute
  path to a certificate file is accepted too. Without a bundle, startup is refused.
- channel_binding, which Neon's connection strings include, may only be "require".

Every new connection then proves, before the pool hands it out, that it reached the database
and role the URL names, without superuser rights, over TLS. The role's other attributes are not
checked: Neon's database owner role has administrative attributes by design.

Pooled endpoints (host names ending in -pooler, PgBouncer in transaction mode) are allowed for
the application: it keeps no session state, and psycopg's automatic prepared statements are
switched off for them. Migrations need the direct endpoint (app.db.release).

Error messages never contain the URL or any value taken from it.
"""

import ipaddress
import os
import ssl
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, LiteralString

from app.config import Settings
from app.db.safety import (
    LOCAL_PORT,
    LOOPBACK_HOSTS,
    UNSAFE_LIBPQ_VARIABLES,
    DatabaseSession,
    parse_connection_url,
    reject_variables,
)
from app.test_database_guard import DEVELOPMENT_DATABASE, DEVELOPMENT_ROLE, TEST_DATABASE, TEST_ROLE

PRODUCTION_PARAMETERS: Final = frozenset(
    {
        "host",
        "port",
        "dbname",
        "user",
        "password",
        "sslmode",
        "sslrootcert",
        "channel_binding",
        "connect_timeout",
        "application_name",
    }
)
DEFAULT_PORT: Final = "5432"
REQUIRED_SSLMODE: Final = "verify-full"
SYSTEM_ROOT_CERTIFICATES: Final = "system"
POOLER_SUFFIX: Final = "-pooler"

# The two PostgreSQL servers on the development machine: the project's own (5433) and the
# unrelated EnterpriseDB server (5432). Production never connects to either.
_LOCAL_SERVER_PORTS: Final = frozenset({LOCAL_PORT, "5432"})

# Where operating systems keep their CA bundle (one PEM file of trusted roots), after Python's own
# default: Debian/Ubuntu (Render), RHEL/Fedora, macOS/Alpine, SUSE.
SYSTEM_BUNDLE_FILES: Final = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/cert.pem",
    "/etc/ssl/ca-bundle.pem",
)


class ProductionDatabaseError(RuntimeError):
    """The production database settings are missing or unsafe. Never contains their values."""


@dataclass(frozen=True)
class ProductionTarget:
    """Where the production URL connects. Never holds the password."""

    host: str
    port: str
    dbname: str
    user: str

    @property
    def pooled(self) -> bool:
        """Neon's pooled endpoints add -pooler to the endpoint name, the host's first label."""
        return self.host.split(".", 1)[0].endswith(POOLER_SUFFIX)


def _is_ip_address(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def _check_port(port: str) -> str:
    if not port.isascii() or not port.isdigit() or not 1 <= int(port) <= 65535:
        raise ProductionDatabaseError("DATABASE_URL must use a single numeric port.")
    return port


def _check_host(host: str, port: str) -> None:
    if "," in host:
        raise ProductionDatabaseError("DATABASE_URL lists more than one host. Use a single host.")
    if host.startswith(("/", "@")):
        raise ProductionDatabaseError("DATABASE_URL must connect over TCP, not through a Unix socket.")
    if _is_ip_address(host):
        raise ProductionDatabaseError(
            "DATABASE_URL must name its host (for example the Neon endpoint), not an IP address: "
            "sslmode=verify-full checks the certificate against that name."
        )
    if host.lower() in LOOPBACK_HOSTS and port in _LOCAL_SERVER_PORTS:
        raise ProductionDatabaseError(
            "DATABASE_URL points at a PostgreSQL server on this machine (port 5432 or 5433). "
            "Production never uses the local development or test servers."
        )


def system_certificate_bundle(candidates: tuple[str, ...] | None = None) -> str | None:
    """The operating system's CA bundle file, or None when there is none."""
    if candidates is None:
        defaults = ssl.get_default_verify_paths()
        candidates = tuple(path for path in (defaults.cafile, defaults.openssl_cafile) if path) + SYSTEM_BUNDLE_FILES
    return next((path for path in candidates if os.path.isfile(path)), None)


def _check_tls(params: dict[str, str]) -> None:
    if params.get("sslmode") != REQUIRED_SSLMODE:
        raise ProductionDatabaseError(
            "DATABASE_URL must set sslmode=verify-full, so the server's certificate and host name are "
            "verified. Neon's sslmode=require does not verify them."
        )
    root = params.get("sslrootcert", SYSTEM_ROOT_CERTIFICATES)
    if root == SYSTEM_ROOT_CERTIFICATES:
        bundle = system_certificate_bundle()
        if bundle is None:
            raise ProductionDatabaseError(
                "No system CA certificate bundle was found for verifying the database server. Set "
                "sslrootcert in DATABASE_URL to the absolute path of a certificate file."
            )
        params["sslrootcert"] = bundle
    elif not (os.path.isabs(root) and os.path.isfile(root)):
        raise ProductionDatabaseError(
            "DATABASE_URL's sslrootcert must be system (the operating system's certificates) or the "
            "absolute path of an existing certificate file."
        )
    if params.get("channel_binding", "require") != "require":
        raise ProductionDatabaseError("DATABASE_URL's channel_binding may only be require.")


def production_parameters(settings: Settings, environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """The validated libpq parameters (including the password) for the production database."""
    if settings.test_database_url is not None:
        raise ProductionDatabaseError("TEST_DATABASE_URL must not be set when APP_ENV=production.")
    url = settings.database_url.get_secret_value() if settings.database_url else ""
    if not url.strip():
        raise ProductionDatabaseError("DATABASE_URL is required when APP_ENV=production.")
    reject_variables(
        environ,
        UNSAFE_LIBPQ_VARIABLES,
        reason="They can change which server or database libpq connects to. Unset them.",
        error=ProductionDatabaseError,
    )
    params = parse_connection_url(
        url, name="DATABASE_URL", purpose="production", error=ProductionDatabaseError, allowed=PRODUCTION_PARAMETERS
    )
    missing = [key for key in ("host", "dbname", "user", "password") if not params.get(key)]
    if missing:
        raise ProductionDatabaseError(
            f"DATABASE_URL must set {', '.join(missing)} explicitly, so libpq never falls back to its "
            "environment variables, password files or defaults."
        )
    params["port"] = _check_port(params.get("port") or DEFAULT_PORT)
    _check_host(params["host"], params["port"])
    if params["dbname"] in (DEVELOPMENT_DATABASE, TEST_DATABASE) or params["user"] in (DEVELOPMENT_ROLE, TEST_ROLE):
        raise ProductionDatabaseError(
            "DATABASE_URL names this project's local development or test database or role. "
            "Production uses its own database."
        )
    _check_tls(params)
    return params


def production_target(params: Mapping[str, str]) -> ProductionTarget:
    return ProductionTarget(host=params["host"], port=params["port"], dbname=params["dbname"], user=params["user"])


PRODUCTION_IDENTITY_QUERY: LiteralString = (
    "SELECT current_database(), current_user, session_user, current_setting('is_superuser')"
)


def verify_production_identity(session: DatabaseSession, target: ProductionTarget, *, refusal: str) -> None:
    """Confirms over the live connection that it reached the named database and role over TLS."""
    if not _uses_tls(session):
        raise ProductionDatabaseError(f"{refusal}: the connection does not use TLS.")
    row = session.execute(PRODUCTION_IDENTITY_QUERY).fetchone()
    if row is None:
        raise ProductionDatabaseError(f"{refusal}: the connection's identity could not be read.")
    current_database, current_user, session_user, is_superuser = row
    if current_database != target.dbname:
        raise ProductionDatabaseError(f"{refusal}: connected to a database other than the one DATABASE_URL names.")
    if current_user != target.user or session_user != target.user:
        raise ProductionDatabaseError(f"{refusal}: connected as a role other than the one DATABASE_URL names.")
    if is_superuser != "off":
        raise ProductionDatabaseError(f"{refusal}: the connection has superuser privileges.")


def _uses_tls(session: Any) -> bool:
    # libpq's own view of the connection (PQsslInUse). Neon's proxy terminates TLS, so the server
    # side (pg_stat_ssl) would not show it; the client side is what matters.
    pgconn = getattr(session, "pgconn", None)
    return bool(getattr(pgconn, "ssl_in_use", False))
