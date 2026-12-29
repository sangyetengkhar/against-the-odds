"""Exactly which data, rules and query settings an experiment used, as one short record.

    uv run --locked python -m app.canonical.dataset

dataset_identity() reads every canonical row and reduces it to hashes. Two databases built from the same
sources and decisions have the same identity: generated ids and the times of the import are left out, and
a reference to another row counts as that row's content. Any other change gives another identity, also one made
by hand. Nothing is stored: the record belongs to the experiment.

A record is enough to tell whether a result can be reproduced, and to rebuild the data: it names every
source revision with its checksum. It does not contain the data.
"""

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, Final, TextIO

from sqlalchemy import Connection, text

from app.canonical.availability import QueryMode
from app.canonical.eligibility import policy_document, policy_fingerprint
from app.canonical.history import QUERY_VERSION
from app.canonical.sources import Operation
from app.config import Settings
from app.db.engine import open_application_database
from app.db.migrations import CANONICAL_TABLES, inspect_schema

# Column -> the table it refers to. The other columns named *_id are the sources' own identifiers.
_REFERENCES: Final[Mapping[str, str]] = {
    "source_id": "data_sources",
    "source_revision_id": "source_revisions",
    "competition_id": "competitions",
    "season_id": "seasons",
    "stage_id": "stages",
    "next_stage_id": "stages",
    "team_id": "teams",
    "home_team_id": "teams",
    "away_team_id": "teams",
    "fixture_id": "fixtures",
    "manager_id": "managers",
    "venue_id": "venues",
    "appointment_id": "appointments",
    "team_venue_id": "team_venues",
}
_OWN_IDENTIFIERS: Final = frozenset({"external_id", "statement_id"})
# When a row was written here, and a text that names a generated id. What was seen when still counts
# where it matters: a correction's available_at is part of its row.
_NOT_CONTENT: Final = frozenset({"id", "recorded_at", "retrieved_at", "linked_at", "detected_at", "resolution"})
_WITHOUT_LOG: Final = tuple(table for table in reversed(CANONICAL_TABLES) if table != "ingestion_runs")
_GROUPS: Final[Mapping[str, frozenset[str]]] = {
    "sources": frozenset({"data_sources", "source_permissions", "source_revisions"}),
    "decisions": frozenset(
        {
            "stage_rule_evidence", "team_names", "standings_adjustments", "fixture_rulings", "stage_groups",
            "fixture_events", "data_issues", "home_ground_checks",
        }
    ),
}  # fmt: skip


@dataclass(frozen=True)
class DatasetIdentity:
    dataset_id: str  # of everything below
    schema_revision: str
    sources: str  # their terms, permissions and every pinned revision
    decisions: str  # what people decided: rulings, points, rule evidence, open issues, checks, spellings
    facts: str  # everything else
    manifest: tuple[tuple[str, str, str, str], ...]  # source, locator, revision, sha256
    rows: int


def dataset_identity(connection: Connection) -> DatasetIdentity:
    revision = inspect_schema(connection).revision
    if revision is None:
        raise RuntimeError("the database has no managed schema")
    hashes: dict[str, dict[int, str]] = {}  # table -> generated id -> hash of the row's content
    digests: dict[str, str] = {}
    count = 0
    for table in _WITHOUT_LOG:  # what others refer to comes first
        found = []
        hashes[table] = {}
        for row in connection.execute(text(f"SELECT * FROM {table}")).mappings():  # noqa: S608 - module constant
            content = _hash({name: _content(name, value, hashes) for name, value in row.items() if _counts(name)})
            found.append(content)
            if "id" in row:
                hashes[table][row["id"]] = content
        digests[table] = _hash(sorted(found))
        count += len(found)
    parts = {name: _hash({table: digests[table] for table in sorted(tables)}) for name, tables in _GROUPS.items()}
    others = sorted(set(_WITHOUT_LOG).difference(*_GROUPS.values()))
    parts["facts"] = _hash({table: digests[table] for table in others})
    return DatasetIdentity(
        dataset_id=_hash({"schema": revision, **parts}),
        schema_revision=revision,
        sources=parts["sources"],
        decisions=parts["decisions"],
        facts=parts["facts"],
        manifest=_manifest(connection),
        rows=count,
    )


def _manifest(connection: Connection) -> tuple[tuple[str, str, str, str], ...]:
    rows = connection.execute(
        text("""
            SELECT d.key, r.locator, r.revision, r.content_sha256 FROM source_revisions r
            JOIN data_sources d ON d.id = r.source_id ORDER BY d.key, r.locator, r.revision
        """)
    )
    return tuple((row[0], row[1], row[2], row[3]) for row in rows)


def experiment_record(
    identity: DatasetIdentity, *, mode: QueryMode, purpose: Operation, cutoffs: str
) -> dict[str, Any]:
    """What to keep with a result. `cutoffs`: how each cutoff follows from its match, in words or numbers."""
    if not cutoffs.strip():
        raise ValueError("a result without its cutoff rule cannot be repeated")
    record = {
        "dataset": identity.dataset_id,
        "schema": identity.schema_revision,
        "sources": identity.sources,
        "decisions": identity.decisions,
        "facts": identity.facts,
        "queryVersion": QUERY_VERSION,
        "policy": policy_fingerprint(),
        "mode": mode.value,
        "purpose": purpose.value,
        "cutoffs": cutoffs,
        "times": "verified" if mode is QueryMode.STRICT else "partly assumed: not proven free of leakage",
    }
    return {"id": _hash(record), **record}


def _counts(column: str) -> bool:
    return column not in _NOT_CONTENT


def _content(column: str, value: Any, hashes: Mapping[str, Mapping[int, str]]) -> Any:
    if value is None:
        return None
    if column == "resolved_at":
        return True
    if column.endswith("_id") and column not in _OWN_IDENTIFIERS:
        return hashes[_REFERENCES[column]][value]
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    return value if isinstance(value, bool | int | float | str | list) else str(value)


def _hash(value: Any) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def main(argv: Sequence[str] | None = None, *, settings: Settings | None = None, stdout: TextIO = sys.stdout) -> int:
    description = __doc__.split("\n")[0]
    argparse.ArgumentParser(prog="python -m app.canonical.dataset", description=description).parse_args(argv)
    current = settings or Settings()
    if current.app_env != "development":
        print("Refused: this command is only for APP_ENV=development.", file=stdout)
        return 1
    database = open_application_database(current)
    try:
        with database.connect() as connection:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            identity = dataset_identity(connection)
    finally:
        database.dispose()
    document = {
        "dataset": identity.dataset_id,
        "schema": identity.schema_revision,
        "sources": identity.sources,
        "decisions": identity.decisions,
        "facts": identity.facts,
        "rows": identity.rows,
        "queryVersion": QUERY_VERSION,
        "policy": policy_document() | {"fingerprint": policy_fingerprint()},
        "manifest": [
            dict(zip(("source", "locator", "revision", "sha256"), entry, strict=True)) for entry in identity.manifest
        ],
    }
    print(json.dumps(document, indent=2, ensure_ascii=False), file=stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
