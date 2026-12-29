"""Writes app/canonical/reference.py to the development database.

Run from backend/ (settings from backend/.env, APP_ENV=development):

    uv run --locked python -m app.canonical.load_reference            # dry run: shows the changes
    uv run --locked python -m app.canonical.load_reference --apply

Repeating it changes nothing. A value that differs from the reference data is updated and listed;
rows are never deleted, and a stored rule that the reference data no longer has stops the import.
"""

import argparse
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, time
from typing import Any, Final, TextIO

from sqlalchemy import Connection, text

from app.canonical.availability import Availability
from app.canonical.command import run_command
from app.canonical.ingestion import ImportResult, IngestionError, run_import
from app.canonical.reference import ALL_SEASONS, COMPETITIONS, SOURCES, Season, Stage
from app.canonical.regulations import CHECKED
from app.config import Settings
from app.db.engine import Database

JOB: Final = "reference-data"
SOURCE: Final = "project"


def load_reference(database: Database | Connection, *, apply: bool) -> ImportResult:
    return run_import(database, _load, source=SOURCE, job=JOB, scope="all", apply=apply)


def _load(connection: Connection, result: ImportResult) -> None:
    sources: dict[str, int] = {}
    for source in SOURCES:
        values = {
            "name": source.name,
            "homepage_url": source.homepage_url,
            "licence_name": source.licence_name,
            "licence_url": source.licence_url,
            "attribution": source.attribution,
            "share_alike": source.share_alike,
            "delete_on_termination": source.delete_on_termination,
            "origin_note": source.origin_note,
            "terms_reviewed_on": source.terms_reviewed_on,
        }
        sources[source.key] = save_row(connection, result, "data_sources", {"key": source.key}, values, returning="id")
        for operation, (decision, basis) in source.permissions.items():
            key = {"source_id": sources[source.key], "operation": operation.value}
            save_row(connection, result, "source_permissions", key, {"decision": decision.value, "basis": basis})

    competitions: dict[str, int] = {}
    for competition in COMPETITIONS:
        values = {
            "name": competition.name,
            "kind": competition.kind,
            "country_code": competition.country_code,
            "time_zone": competition.time_zone,
        }
        competition_id = save_row(connection, result, "competitions", {"key": competition.key}, values, returning="id")
        competitions[competition.key] = competition_id
        for source_key, external_id in competition.external_ids.items():
            key = {"source_id": sources[source_key], "external_id": external_id}
            own_times = source_key == "openfootball"  # football-data.org's times are UTC and not stored here
            values = {
                "competition_id": competition_id,
                "time_zone": competition.time_zone if own_times else None,
                "time_zone_basis": competition.openfootball_time_zone_basis if own_times else None,
            }
            save_row(connection, result, "competition_external_ids", key, values)

    for season in ALL_SEASONS:
        _load_season(connection, result, competitions[season.competition], season)


def _load_season(connection: Connection, result: ImportResult, competition_id: int, season: Season) -> None:
    key = {"competition_id": competition_id, "start_year": season.start_year}
    values = {"end_year": season.start_year + 1, "starts_on": season.starts_on, "ends_on": season.ends_on}
    season_id = save_row(connection, result, "seasons", key, values, returning="id")
    # A format is announced before the season; the first day is the latest it can have been known.
    known_at = datetime.combine(season.starts_on, time(), tzinfo=UTC)
    stage_ids = {
        stage.key: save_row(
            connection,
            result,
            "stages",
            {"season_id": season_id, "key": stage.key},
            _stage_values(stage, position)
            | {
                "availability": Availability.RECONSTRUCTED.value,
                "available_at": known_at,
                "availability_basis": "first day of the season",
            },
            returning="id",
        )
        for position, stage in enumerate(season.stages, start=1)
    }
    refuse_unexpected(connection, "stages", "id", {"season_id": season_id}, set(stage_ids.values()))
    for stage in season.stages:
        stage_id = stage_ids[stage.key]
        for rule in stage.rules:
            evidence = _evidence(season, stage, rule)
            save_row(connection, result, "stage_rule_evidence", {"stage_id": stage_id, "rule": rule}, evidence)
        refuse_unexpected(connection, "stage_rule_evidence", "rule", {"stage_id": stage_id}, set(stage.rules))
        positions = set()
        for outcome in stage.outcomes:
            next_stage_id = None if outcome.next_stage is None else stage_ids[outcome.next_stage]
            values = {"season_id": season_id, "outcome": outcome.outcome, "next_stage_id": next_stage_id}
            for position in outcome.positions:
                positions.add(position)
                save_row(connection, result, "stage_outcomes", {"stage_id": stage_id, "position": position}, values)
        refuse_unexpected(connection, "stage_outcomes", "position", {"stage_id": stage_id}, positions)


def _evidence(season: Season, stage: Stage, rule: str) -> dict[str, Any]:
    assumption = stage.assumptions.get(rule)
    checked = CHECKED.get((season.competition, season.start_year, stage.key), {}).get(rule)
    if checked is not None:
        return {
            "status": checked.status,
            "reference_url": checked.url,
            "note": checked.note,
            "edition": checked.edition,
            "checked_on": checked.checked_on,
        }
    if assumption is None:
        raise IngestionError(f"{season.competition} {season.start_year} {stage.key}: nothing supports the {rule}")
    return {
        "status": "assumed",
        "reference_url": None,
        "note": assumption,
        "edition": None,
        "checked_on": None,
    }


def _stage_values(stage: Stage, position: int) -> dict[str, Any]:
    return {
        "name": stage.name,
        "kind": stage.kind,
        "position": position,
        "team_count": stage.team_count,
        "group_count": stage.group_count,
        "matches_per_team": stage.matches_per_team,
        "points_win": 3 if stage.is_table else None,
        "points_draw": 1 if stage.is_table else None,
        "tiebreakers": None if stage.tiebreakers is None else list(stage.tiebreakers),
        "head_to_head_after_all_meetings": stage.head_to_head_after_all_meetings,
        "legs": stage.legs,
        "away_goals_rule": stage.away_goals_rule,
        "extra_time": None if stage.is_table else True,
        "penalties": None if stage.is_table else True,
        "neutral_venue": None if stage.is_table else stage.legs == 1,
        "reference_url": stage.reference_url,
    }


def save_row(
    connection: Connection,
    result: ImportResult,
    table: str,
    key: Mapping[str, Any],
    values: Mapping[str, Any],
    *,
    returning: str | None = None,
) -> Any:
    """Inserts the row, or updates the columns that differ. Table and column names come from this
    module only; every value is a bound parameter."""
    returned = returning or next(iter(key))
    where = " AND ".join(f"{column} = :{column}" for column in key)
    columns = ", ".join([returned, *(column for column in values if column != returned)])
    existing = (
        connection.execute(text(f"SELECT {columns} FROM {table} WHERE {where}"), key)  # noqa: S608
        .mappings()
        .one_or_none()
    )
    if existing is None:
        names = [*key, *values]
        statement = (
            f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join(f':{name}' for name in names)}) "  # noqa: S608
            f"RETURNING {returned}"
        )
        result.inserted += 1
        result.inserted_by_table[table] += 1
        return connection.execute(text(statement), {**key, **values}).scalar_one()
    changed = {column: value for column, value in values.items() if existing[column] != value}
    if changed:
        assignments = ", ".join(f"{column} = :{column}" for column in changed)
        connection.execute(text(f"UPDATE {table} SET {assignments} WHERE {where}"), {**key, **changed})  # noqa: S608
        result.updated += 1
        label = ", ".join(f"{column}={value}" for column, value in key.items())
        result.changes += [f"{table} ({label}): {name} {existing[name]!r} -> {changed[name]!r}" for name in changed]
    else:
        result.unchanged += 1
    return existing[returned]


def refuse_unexpected(
    connection: Connection, table: str, column: str, scope: Mapping[str, Any], expected: set[Any]
) -> None:
    where = " AND ".join(f"{name} = :{name}" for name in scope) or "TRUE"
    stored = set(connection.execute(text(f"SELECT {column} FROM {table} WHERE {where}"), scope).scalars())  # noqa: S608
    if stored - expected:
        label = ", ".join(f"{name}={value}" for name, value in scope.items()) or "all"
        raise IngestionError(
            f"{table} ({label}) holds rows the reference data does not have ({column} {sorted(stored - expected)}): "
            "review them, they are never deleted automatically"
        )


def main(argv: Sequence[str] | None = None, *, settings: Settings | None = None, stdout: TextIO = sys.stdout) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.canonical.load_reference", description=__doc__.split("\n")[0])
    parser.add_argument("--apply", action="store_true", help="write the changes (default: show them and roll back)")
    arguments = parser.parse_args(argv)
    return run_command(
        lambda database: load_reference(database, apply=arguments.apply),
        apply=arguments.apply,
        settings=settings,
        stdout=stdout,
    )


if __name__ == "__main__":
    sys.exit(main())
