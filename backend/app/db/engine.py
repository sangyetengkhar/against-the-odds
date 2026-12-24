"""The application's database engine: synchronous SQLAlchemy Core over psycopg 3.

One engine per process, created when the application starts and disposed when it stops
(see app.main). Creating it opens no connection; the pool connects on first use.

Every connection target is validated before the engine exists, and every new connection
proves its identity before the pool hands it out:

- development: DATABASE_URL on this machine (loopback, port 5433), database against_the_odds,
  role ato_dev, with the password in the URL.
- test: TEST_DATABASE_URL, validated by the test database guard. Only the protected test
  lifecycle (tests/database_lifecycle.py) creates this engine, while it holds the shared lock.
- production: DATABASE_URL (Neon), with verified TLS (sslmode=verify-full) and every rule in
  app.db.production. Each new connection checks its database, role and TLS.

The engine URL is assembled from the parsed parameters, never by editing the string, so
nothing missing can be filled in from PGHOST, PGPORT or other libpq defaults.
"""

import os
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any, Final

from sqlalchemy import URL, Connection, Engine, create_engine, event
from sqlalchemy.pool import ConnectionPoolEntry, PoolProxiedConnection

from app.config import Settings
from app.db.production import (
    ProductionDatabaseError,
    production_parameters,
    production_target,
    verify_production_identity,
)
from app.db.safety import (
    SESSION_FORMAT_VARIABLES,
    UNSAFE_LIBPQ_VARIABLES,
    DatabaseSession,
    Resolver,
    check_local_target,
    parse_connection_url,
    reject_variables,
    resolve_host,
    verify_identity,
    verify_role_privileges,
)
from app.test_database_guard import (
    DEVELOPMENT_DATABASE,
    DEVELOPMENT_ROLE,
    TEST_DATABASE,
    TEST_ROLE,
    validate_test_database,
    verify_connected_identity,
)

# Pool limits: ten connections in total, as the Express pool (max: 10). A request waits at most
# ten seconds for a free connection. pool_pre_ping replaces connections the server has closed
# (Neon closes idle ones when it scales to zero).
POOL_SIZE: Final = 5
MAX_OVERFLOW: Final = 5
POOL_TIMEOUT_SECONDS: Final = 10
CONNECT_TIMEOUT_SECONDS: Final = 10
APPLICATION_NAME: Final = "against-the-odds-backend"
# Production only: replace connections older than five minutes. Neon closes idle connections and
# suspends its compute after five idle minutes on the free plan; pool_pre_ping already replaces a
# dead connection on checkout, and recycling keeps the pool from holding stale ones at all.
PRODUCTION_POOL_RECYCLE_SECONDS: Final = 300

# Parameters copied from the validated URL into the engine URL's query string.
_QUERY_PARAMETERS = ("hostaddr", "sslmode", "sslrootcert", "channel_binding", "connect_timeout", "application_name")

type ConnectionHook = Callable[[DatabaseSession], None]


class DatabaseConfigurationError(RuntimeError):
    """The database settings are missing, unsafe or not allowed in this environment."""


def _refusal(app_env: str) -> str:
    return "Refusing the test database connection" if app_env == "test" else "Refusing the database connection"


def _development_parameters(settings: Settings, environ: Mapping[str, str], resolve: Resolver) -> dict[str, str]:
    url = settings.database_url.get_secret_value() if settings.database_url else ""
    if not url.strip():
        raise DatabaseConfigurationError("DATABASE_URL is required when APP_ENV=development.")
    reject_variables(
        environ,
        UNSAFE_LIBPQ_VARIABLES,
        reason="They can change which server or database libpq connects to. Unset them.",
        error=DatabaseConfigurationError,
    )
    params = parse_connection_url(url, name="DATABASE_URL", purpose="the backend", error=DatabaseConfigurationError)
    target = check_local_target(params, name="DATABASE_URL", resolve=resolve, error=DatabaseConfigurationError)
    if not params.get("password"):
        raise DatabaseConfigurationError(
            "DATABASE_URL must include the password, so libpq never reads PGPASSWORD or a password file."
        )
    if target.dbname == TEST_DATABASE or target.user == TEST_ROLE:
        raise DatabaseConfigurationError("DATABASE_URL points at the test database or role. Development uses its own.")
    if target.dbname != DEVELOPMENT_DATABASE:
        raise DatabaseConfigurationError(f"DATABASE_URL must name the database {DEVELOPMENT_DATABASE}.")
    if target.user != DEVELOPMENT_ROLE:
        raise DatabaseConfigurationError(f"DATABASE_URL must connect as the role {DEVELOPMENT_ROLE}.")
    return params


def _test_parameters(settings: Settings, environ: Mapping[str, str], resolve: Resolver) -> dict[str, str]:
    validate_test_database(settings, environ=environ, resolve=resolve)  # raises UnsafeTestDatabaseError
    if settings.test_database_url is None:  # already enforced by the guard; repeated for the type checker
        raise DatabaseConfigurationError("TEST_DATABASE_URL is required when APP_ENV=test.")
    return parse_connection_url(
        settings.test_database_url.get_secret_value(),
        name="TEST_DATABASE_URL",
        purpose="database tests",
        error=DatabaseConfigurationError,
    )


def connection_parameters(
    settings: Settings, *, environ: Mapping[str, str] = os.environ, resolve: Resolver = resolve_host
) -> dict[str, str]:
    """The validated libpq parameters (including the password) for this environment's database."""
    reject_variables(
        environ,
        SESSION_FORMAT_VARIABLES,
        reason="They change how PostgreSQL formats dates, times or text in this session. Unset them.",
        error=DatabaseConfigurationError,
    )
    if settings.app_env == "production":
        try:
            return production_parameters(settings, environ)
        except ProductionDatabaseError as error:
            raise DatabaseConfigurationError(str(error)) from None
    if settings.app_env == "test":
        return _test_parameters(settings, environ, resolve)
    return _development_parameters(settings, environ, resolve)


def engine_url(params: Mapping[str, str]) -> URL:
    """Builds the SQLAlchemy URL from explicit parameters. Its str() and repr() hide the password."""
    query = {key: params[key] for key in _QUERY_PARAMETERS if key in params}
    query.setdefault("connect_timeout", str(CONNECT_TIMEOUT_SECONDS))
    query.setdefault("application_name", APPLICATION_NAME)
    return URL.create(
        "postgresql+psycopg",
        username=params["user"],
        password=params.get("password"),
        host=params["host"],
        port=int(params["port"]),
        database=params["dbname"],
        query=query,
    )


def _identity_check(settings: Settings, params: Mapping[str, str]) -> ConnectionHook:
    refusal = _refusal(settings.app_env)
    if settings.app_env == "production":
        target = production_target(params)

        def check_production(session: DatabaseSession) -> None:
            try:
                verify_production_identity(session, target, refusal=refusal)
            except ProductionDatabaseError as error:
                raise DatabaseConfigurationError(str(error)) from None

        return check_production

    def check(session: DatabaseSession) -> None:
        if settings.app_env == "test":
            verify_connected_identity(session)
        else:
            verify_identity(
                session,
                database=DEVELOPMENT_DATABASE,
                role=DEVELOPMENT_ROLE,
                refusal=refusal,
                error=DatabaseConfigurationError,
            )
        verify_role_privileges(session, refusal=refusal, error=DatabaseConfigurationError)

    return check


def _run_hooks(dbapi_connection: Any, hooks: tuple[ConnectionHook, ...]) -> None:
    # The checks run outside SQLAlchemy's transaction handling, so end the transaction they
    # opened: the pool must hand out an idle connection. (Session-level advisory locks taken
    # here are kept: PostgreSQL does not release them on rollback.)
    try:
        for hook in hooks:
            hook(dbapi_connection)
    finally:
        dbapi_connection.rollback()


def create_database_engine(
    settings: Settings,
    *,
    pool_size: int = POOL_SIZE,
    max_overflow: int = MAX_OVERFLOW,
    environ: Mapping[str, str] = os.environ,
    resolve: Resolver = resolve_host,
    on_connect: ConnectionHook | None = None,
    on_checkout: ConnectionHook | None = None,
) -> Engine:
    """Validates the settings and creates the engine. Opens no connection.

    Every new connection passes the identity and privilege checks, then `on_connect`; if any
    check fails, SQLAlchemy closes that connection and the error reaches the caller.
    `on_checkout` runs each time the pool hands out a connection.
    """
    params = connection_parameters(settings, environ=environ, resolve=resolve)
    production = settings.app_env == "production"
    engine = create_engine(
        engine_url(params),
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=POOL_TIMEOUT_SECONDS,
        pool_pre_ping=True,
        pool_recycle=PRODUCTION_POOL_RECYCLE_SECONDS if production else -1,
        # SQL parameters (emails, password hashes) never appear in logs or error messages.
        hide_parameters=True,
        connect_args=_connect_arguments(settings, params),
    )

    connect_hooks = (_identity_check(settings, params), *([on_connect] if on_connect else []))

    @event.listens_for(engine, "connect")
    def _verify_new_connection(dbapi_connection: Any, _record: ConnectionPoolEntry) -> None:
        _run_hooks(dbapi_connection, connect_hooks)

    if on_checkout is not None:
        checkout_hooks = (on_checkout,)

        @event.listens_for(engine, "checkout")
        def _verify_checkout(
            dbapi_connection: Any, _record: ConnectionPoolEntry, _proxy: PoolProxiedConnection
        ) -> None:
            _run_hooks(dbapi_connection, checkout_hooks)

    return engine


def _connect_arguments(settings: Settings, params: Mapping[str, str]) -> dict[str, Any]:
    if settings.app_env == "production" and production_target(params).pooled:
        # PgBouncer in transaction mode may run each transaction on a different server connection.
        # Neon's pooler supports protocol-level prepared statements, but nothing here needs them,
        # so psycopg's automatic preparation (after five runs of a query) is simply switched off.
        return {"prepare_threshold": None}
    return {}


class Database:
    """The application's handle on the engine, with the two ways code may use a connection.

    - `connect()`: for reads. Anything not committed is rolled back when the block ends.
    - `transaction()`: for writes. Commits when the block ends normally and rolls back if it
      raises. All statements in the block succeed or fail together.

    Either way the connection always returns to the pool, also after an error.
    """

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    @contextmanager
    def connect(self) -> Iterator[Connection]:
        with self._engine.connect() as connection:
            yield connection

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        with self._engine.begin() as connection:
            yield connection

    def dispose(self) -> None:
        """Closes every pooled connection. Connections still checked out close when returned."""
        self._engine.dispose()


def open_application_database(settings: Settings) -> Database:
    """The database for a running application: development, or production with its own rules."""
    if settings.app_env == "test":
        raise DatabaseConfigurationError(
            "With APP_ENV=test the application does not open its own database: the protected test "
            "lifecycle provides it while holding the shared test database lock."
        )
    return Database(create_database_engine(settings))
