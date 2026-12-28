"""Schema migrations with Alembic, and the safe adoption of databases created by schema.sql.

A database is in one of four states (inspect_schema):

- EMPTY: none of the application tables and no alembic_version table.
- UNMANAGED: the application tables exist without alembic_version (created by schema.sql, as
  every V1 database was). It can be adopted only if its catalog is identical to the baseline
  snapshot (migrations/catalog/0001_baseline.json).
- MANAGED: alembic_version names one known revision and the catalog matches that revision's
  snapshot (migrations/catalog/<revision>.json, beside the revision scripts).
- INCOMPATIBLE: anything else (a missing or extra table, column, constraint, index or sequence,
  a different type or default, an unknown or repeated revision, other objects in the schema).
  Nothing is changed; the report lists every difference.

upgrade() runs in the caller's transaction, after taking a transaction-scoped advisory lock so
that two upgrades never run at once (the second waits, then finds the work done). An EMPTY
database is built from the migrations; a MANAGED one is upgraded; an UNMANAGED one is stamped
with the baseline (no table is touched, so its data and sequences stay exactly as they were)
and then upgraded, but only when the caller asks for adoption; an INCOMPATIBLE one is refused.
After any change the catalog is checked against the snapshot of the revision reached. Because
PostgreSQL runs DDL in transactions, a failure anywhere leaves the database as it was.

The caller chooses the database and is responsible for having checked it: the tests pass only
connections to the protected test database (tests/database_lifecycle.py). Nothing here reads
settings or opens connections, and migrations/env.py refuses to run without a connection
from this module. See migrations/README.md for the commands, backups and the production plan.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, text

BACKEND_DIR: Final = Path(__file__).resolve().parents[2]
ALEMBIC_INI: Final = BACKEND_DIR / "alembic.ini"
BASELINE: Final = "0001_baseline"
# The tables of the baseline, which the application serves from.
APPLICATION_TABLES: Final = ("users", "matches", "predictions")
# Every table the migrations create, in an order in which they can be listed or dropped together.
CANONICAL_TABLES: Final = (
    "fixture_venues",
    "home_ground_checks",
    "team_venue_versions",
    "team_venues",
    "venue_capacities",
    "venue_names",
    "venue_details",
    "appointment_versions",
    "appointments",
    "venue_external_ids",
    "venues",
    "manager_external_ids",
    "managers",
    "fixture_events",
    "stage_groups",
    "fixture_rulings",
    "standings_adjustments",
    "data_issues",
    "fixture_results",
    "fixture_schedules",
    "fixtures",
    "stage_rule_evidence",
    "season_teams",
    "team_external_ids",
    "team_names",
    "teams",
    "stage_outcomes",
    "stages",
    "seasons",
    "competition_external_ids",
    "competitions",
    "ingestion_runs",
    "source_revisions",
    "source_permissions",
    "data_sources",
)
MANAGED_TABLES: Final = APPLICATION_TABLES + CANONICAL_TABLES
VERSION_TABLE: Final = "alembic_version"
SCHEMA: Final = "public"

# pg_advisory_xact_lock key for migrations: "ATO_MIGR" in ASCII. Different from the test
# database lock ("ATO_TEST"), which the tests hold at the same time.
MIGRATION_LOCK_KEY: Final = 0x41544F5F4D494752


class SchemaState(StrEnum):
    EMPTY = "empty"
    UNMANAGED = "unmanaged"
    MANAGED = "managed"
    INCOMPATIBLE = "incompatible"


@dataclass(frozen=True)
class SchemaReport:
    state: SchemaState
    revision: str | None = None
    problems: tuple[str, ...] = field(default_factory=tuple)


class SchemaError(RuntimeError):
    """The database is not in a state this module may change. Nothing was changed."""

    def __init__(self, message: str, report: SchemaReport) -> None:
        details = "".join(f"\n- {problem}" for problem in report.problems)
        super().__init__(f"{message}{details}")
        self.report = report


# ---- reading the catalog ----

_RELATIONS = text("""
    SELECT c.relname AS name, c.relkind::text AS kind, c.relrowsecurity AS row_security
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = :schema AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S', 'c')
    ORDER BY c.relname
""")
_COLUMNS = text("""
    SELECT c.relname AS table_name, a.attname AS name, format_type(a.atttypid, a.atttypmod) AS type,
           a.attnotnull AS not_null, pg_get_expr(d.adbin, d.adrelid) AS default_value,
           a.attidentity::text AS identity, a.attgenerated::text AS generated
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
    WHERE n.nspname = :schema AND c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped
    ORDER BY c.relname, a.attname
""")
# Not-null constraints (contype 'n', catalogued from PostgreSQL 18) are left out: nullability is
# compared per column, which works the same on every PostgreSQL version.
_CONSTRAINTS = text("""
    SELECT c.relname AS table_name, k.conname AS name, pg_get_constraintdef(k.oid) AS definition
    FROM pg_constraint k
    JOIN pg_class c ON c.oid = k.conrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = :schema AND k.contype <> 'n'
    ORDER BY c.relname, k.conname
""")
_INDEXES = text("""
    SELECT i.relname AS name, pg_get_indexdef(i.oid) AS definition
    FROM pg_index x
    JOIN pg_class i ON i.oid = x.indexrelid
    JOIN pg_namespace n ON n.oid = i.relnamespace
    WHERE n.nspname = :schema
    ORDER BY i.relname
""")
_SEQUENCES = text("""
    SELECT c.relname AS name, format_type(s.seqtypid, NULL) AS type, s.seqstart AS start,
           s.seqincrement AS increment, s.seqmin AS minimum, s.seqmax AS maximum, s.seqcycle AS cycle,
           (SELECT t.relname || '.' || a.attname
              FROM pg_depend d
              JOIN pg_class t ON t.oid = d.refobjid
              JOIN pg_attribute a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
             WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype IN ('a', 'i')
             LIMIT 1) AS owned_by
    FROM pg_sequence s
    JOIN pg_class c ON c.oid = s.seqrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = :schema
    ORDER BY c.relname
""")
_TRIGGERS = text("""
    SELECT c.relname || '.' || t.tgname AS name
    FROM pg_trigger t
    JOIN pg_class c ON c.oid = t.tgrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = :schema AND NOT t.tgisinternal
    ORDER BY 1
""")
_FUNCTIONS = text("""
    SELECT p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')' AS name
    FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = :schema
    ORDER BY 1
""")
_TYPES = text("""
    SELECT t.typname AS name
    FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
    WHERE n.nspname = :schema AND t.typtype IN ('e', 'd', 'r', 'm') AND t.typelem = 0
    ORDER BY 1
""")


def read_catalog(connection: Connection) -> dict[str, Any]:
    """The application schema as plain data: what adoption compares with the snapshot.

    Covers the public schema except Alembic's own version table: tables (with row security),
    columns by name (type, nullability, default, identity, generated), constraints and indexes
    with PostgreSQL's own definitions, sequences (not their current values) with their owning
    column, and any triggers, views, functions or types (the application has none).
    """
    parameters = {"schema": SCHEMA}

    def rows(query: Any) -> list[dict[str, Any]]:
        return [dict(row) for row in connection.execute(query, parameters).mappings()]

    relations = [row for row in rows(_RELATIONS) if row["name"] not in (VERSION_TABLE, f"{VERSION_TABLE}_pkc")]
    tables: dict[str, Any] = {
        row["name"]: {"rowSecurity": row["row_security"], "columns": {}}
        for row in relations
        if row["kind"] in ("r", "p")
    }
    for column in rows(_COLUMNS):
        if column["table_name"] in tables:
            tables[column["table_name"]]["columns"][column["name"]] = {
                "type": column["type"],
                "notNull": column["not_null"],
                "default": column["default_value"],
                "identity": column["identity"],
                "generated": column["generated"],
            }
    return {
        "tables": tables,
        "otherRelations": {row["name"]: row["kind"] for row in relations if row["kind"] not in ("r", "p", "S", "c")},
        "constraints": {
            f"{row['table_name']}.{row['name']}": row["definition"]
            for row in rows(_CONSTRAINTS)
            if row["table_name"] != VERSION_TABLE
        },
        "indexes": {row["name"]: row["definition"] for row in rows(_INDEXES) if row["name"] != f"{VERSION_TABLE}_pkc"},
        "sequences": {
            row["name"]: {
                "type": row["type"],
                "start": row["start"],
                "increment": row["increment"],
                "minimum": row["minimum"],
                "maximum": row["maximum"],
                "cycle": row["cycle"],
                "ownedBy": row["owned_by"],
            }
            for row in rows(_SEQUENCES)
        },
        "triggers": [row["name"] for row in rows(_TRIGGERS)],
        "functions": [row["name"] for row in rows(_FUNCTIONS)],
        "types": [row["name"] for row in rows(_TYPES)],
    }


def catalog_dir(config: Config) -> Path:
    """The snapshots live in <script_location>/catalog, so a set of revisions brings its own."""
    return Path(ScriptDirectory.from_config(config).dir) / "catalog"


def catalog_snapshot(revision: str, config: Config) -> dict[str, Any] | None:
    path = catalog_dir(config) / f"{revision}.json"
    if not path.is_file():
        return None
    snapshot: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    snapshot.pop("description", None)
    return snapshot


def compare_catalogs(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    """Every difference, in words, so a refused adoption says exactly what to look at."""
    problems: list[str] = []
    _compare_names("table", expected["tables"], actual["tables"], problems)
    for name in sorted(expected["tables"].keys() & actual["tables"].keys()):
        want, have = expected["tables"][name], actual["tables"][name]
        if want["rowSecurity"] != have["rowSecurity"]:
            problems.append(f"table {name}: row security is {have['rowSecurity']}, expected {want['rowSecurity']}")
        _compare_names(f"column of {name}:", want["columns"], have["columns"], problems)
        for column in sorted(want["columns"].keys() & have["columns"].keys()):
            for key, value in want["columns"][column].items():
                found = have["columns"][column].get(key)
                if found != value:
                    problems.append(f"column {name}.{column}: {key} is {found!r}, expected {value!r}")
    for kind, label in (
        ("otherRelations", "relation"),
        ("constraints", "constraint"),
        ("indexes", "index"),
        ("sequences", "sequence"),
    ):
        _compare_names(label, expected[kind], actual[kind], problems)
        for name in sorted(expected[kind].keys() & actual[kind].keys()):
            if expected[kind][name] != actual[kind][name]:
                problems.append(f"{label} {name} is {actual[kind][name]!r}, expected {expected[kind][name]!r}")
    for kind, label in (("triggers", "trigger"), ("functions", "function"), ("types", "type")):
        _compare_names(label, dict.fromkeys(expected[kind]), dict.fromkeys(actual[kind]), problems)
    return problems


def _compare_names(label: str, expected: dict[str, Any], actual: dict[str, Any], problems: list[str]) -> None:
    problems.extend(f"missing {label} {name}" for name in sorted(expected.keys() - actual.keys()))
    problems.extend(f"unexpected {label} {name}" for name in sorted(actual.keys() - expected.keys()))


# ---- state ----


def inspect_schema(connection: Connection, config: Config | None = None) -> SchemaReport:
    """Reads (never changes) the state of the schema. See the module docstring."""
    config = config or alembic_config()
    catalog = read_catalog(connection)
    empty = not catalog["tables"] and _is_empty(catalog)
    if not _has_version_table(connection):
        if empty:
            return SchemaReport(SchemaState.EMPTY)
        return _compare_with(BASELINE, catalog, config, SchemaState.UNMANAGED, revision=None)

    versions = [row[0] for row in connection.execute(text(f"SELECT version_num FROM {VERSION_TABLE}"))]  # noqa: S608 - constant
    if not versions and empty:
        # What `downgrade base` leaves: Alembic's empty version table means "no revision".
        return SchemaReport(SchemaState.EMPTY)
    if len(versions) != 1:
        return SchemaReport(
            SchemaState.INCOMPATIBLE, problems=(f"{VERSION_TABLE} holds {len(versions)} rows, expected 1",)
        )
    revision = versions[0]
    if revision not in known_revisions(config):
        return SchemaReport(SchemaState.INCOMPATIBLE, revision, (f"unknown revision {revision!r}",))
    return _compare_with(revision, catalog, config, SchemaState.MANAGED, revision=revision)


def _compare_with(
    snapshot_revision: str, catalog: dict[str, Any], config: Config, state: SchemaState, *, revision: str | None
) -> SchemaReport:
    snapshot = catalog_snapshot(snapshot_revision, config)
    if snapshot is None:
        return SchemaReport(SchemaState.INCOMPATIBLE, revision, (f"no catalog snapshot for {snapshot_revision}",))
    problems = compare_catalogs(snapshot, catalog)
    if not any(table in catalog["tables"] for table in APPLICATION_TABLES):
        problems.insert(0, "none of the application tables exist, but other objects do")
    return SchemaReport(state if not problems else SchemaState.INCOMPATIBLE, revision, tuple(problems))


def _is_empty(catalog: dict[str, Any]) -> bool:
    return not any(
        catalog[kind]
        for kind in ("otherRelations", "constraints", "indexes", "sequences", "triggers", "functions", "types")
    )


def _has_version_table(connection: Connection) -> bool:
    query = text("SELECT to_regclass(:name) IS NOT NULL")
    return bool(connection.execute(query, {"name": f"{SCHEMA}.{VERSION_TABLE}"}).scalar_one())


# ---- changing it ----


def alembic_config(script_location: Path | None = None) -> Config:
    config = Config(str(ALEMBIC_INI))
    if script_location is not None:
        config.set_main_option("script_location", str(script_location))
    return config


def known_revisions(config: Config | None = None) -> set[str]:
    script = ScriptDirectory.from_config(config or alembic_config())
    return {revision.revision for revision in script.walk_revisions()}


def head_revision(config: Config | None = None) -> str:
    head = ScriptDirectory.from_config(config or alembic_config()).get_current_head()
    if head is None:
        raise RuntimeError("the migrations have no head revision")
    return head


def run_alembic(connection: Connection, action: Callable[[Config], None], config: Config | None = None) -> None:
    """Runs an Alembic command on this connection, inside its current transaction."""
    config = config or alembic_config()
    config.attributes["connection"] = connection
    action(config)


def take_migration_lock(connection: Connection) -> None:
    """Waits until no other migration runs; held until the caller's transaction ends."""
    connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": MIGRATION_LOCK_KEY})


def upgrade(connection: Connection, *, adopt: bool = False, config: Config | None = None) -> SchemaReport:
    """Brings the database to the head revision, in the caller's transaction (see the module
    docstring). Raises SchemaError, having changed nothing, when the database is incompatible,
    or unmanaged without `adopt`. Returns the state reached."""
    take_migration_lock(connection)
    config = config or alembic_config()
    report = inspect_schema(connection, config)
    if report.state is SchemaState.INCOMPATIBLE:
        raise SchemaError("The database schema is not one these migrations can manage", report)
    if report.state is SchemaState.UNMANAGED:
        if not adopt:
            raise SchemaError("The database was created by schema.sql: adopt it explicitly", report)
        run_alembic(connection, lambda cfg: command.stamp(cfg, BASELINE), config)
    run_alembic(connection, lambda cfg: command.upgrade(cfg, "head"), config)

    reached = inspect_schema(connection, config)
    if reached.state is not SchemaState.MANAGED or reached.revision != head_revision(config):
        raise SchemaError("The upgrade did not produce the expected schema", reached)
    return reached
