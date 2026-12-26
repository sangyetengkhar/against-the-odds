"""Versions of a fixture's schedule and result: how they are stored, and what was known when.

Schedule and result are separate facts because they become known at different times. Each is a
list of versions that only grows:

- The first source to state a fact gives the accepted version, if the source may be shown and
  used for forecasts. A different value in a later revision of that source is a correction: a new
  version, known only from when we saw it, and a recorded issue.
- Another source never replaces it. Its versions are kept beside it, not accepted, and a
  difference is recorded as a conflict for a person to decide.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final, LiteralString
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.canonical.availability import AVAILABLE_FACT, Availability, QueryMode, as_of_parameters
from app.canonical.ingestion import ImportResult

# Assumption behind every reconstructed result time: long enough for extra time and penalties.
RESULT_KNOWN_AFTER: Final = timedelta(hours=3)


@dataclass(frozen=True)
class Observation:
    """What one source revision says about one fact of one fixture."""

    values: dict[str, Any]
    availability: Availability
    available_at: datetime | None
    basis: str


@dataclass(frozen=True)
class FactTable:
    name: LiteralString
    columns: tuple[LiteralString, ...]
    # What two sources can contradict each other on. Round names and precision are each source's own.
    comparable: tuple[LiteralString, ...]


SCHEDULE: Final = FactTable(
    "fixture_schedules",
    ("kickoff_precision", "kickoff_date", "kickoff_time", "kickoff_at", "round_label", "matchday", "group_label"),
    ("kickoff_date", "kickoff_at"),
)
_RESULT_COLUMNS: Final = (
    "outcome", "half_time_home", "half_time_away", "full_time_home", "full_time_away",
    "extra_time_home", "extra_time_away", "penalties_home", "penalties_away",
)  # fmt: skip
RESULT: Final = FactTable("fixture_results", _RESULT_COLUMNS, _RESULT_COLUMNS)


@dataclass(frozen=True)
class Revision:
    """The source revision being recorded."""

    id: int
    source_id: int
    source_key: str
    retrieved_at: datetime
    may_be_accepted: bool  # the source's data may be displayed and used for forecasts


# ---- when it was known ----


def schedule_observation(
    *,
    day: date | None,
    clock: time | None,
    carried: bool,
    time_zone: str,
    round_label: str | None,
    matchday: int | None,
    group_label: str | None,
) -> Observation:
    """The sources give the final date, not when it was announced. The start of that day is late
    enough never to reveal a draw or a postponement early."""
    zone = ZoneInfo(time_zone)
    if day is None:
        precision, clock = "unknown", None
    elif clock is None:
        precision = "date"
    else:
        precision = "time_carried" if carried else "time"
    values = {
        "kickoff_precision": precision,
        "kickoff_date": day,
        "kickoff_time": clock,
        "kickoff_at": datetime.combine(day, clock, tzinfo=zone).astimezone(UTC) if day and clock else None,
        "round_label": round_label,
        "matchday": matchday,
        "group_label": group_label,
    }
    if day is None:
        return Observation(values, Availability.UNKNOWN, None, "no date")
    start = datetime.combine(day, time(), tzinfo=zone).astimezone(UTC)
    return Observation(values, Availability.RECONSTRUCTED, start, "start of the match day")


def result_observation(
    outcome: str,
    kickoff: Observation,
    *,
    time_zone: str,
    half_time: tuple[int, int] | None = None,
    full_time: tuple[int, int] | None = None,
    extra_time: tuple[int, int] | None = None,
    penalties: tuple[int, int] | None = None,
) -> Observation:
    values: dict[str, Any] = {"outcome": outcome}
    for name, score in (
        ("half_time", half_time),
        ("full_time", full_time),
        ("extra_time", extra_time),
        ("penalties", penalties),
    ):
        values[f"{name}_home"], values[f"{name}_away"] = score if score is not None else (None, None)
    if outcome != "played":
        # A decision to award or cancel comes days or weeks later, on a date the source lacks.
        return Observation(values, Availability.UNKNOWN, None, f"{outcome}: no date for it")
    if kickoff.values["kickoff_at"] is not None:
        known = kickoff.values["kickoff_at"] + RESULT_KNOWN_AFTER
        return Observation(values, Availability.RECONSTRUCTED, known, "kick-off + 3 h")
    if kickoff.values["kickoff_date"] is not None:
        next_day = datetime.combine(
            kickoff.values["kickoff_date"] + timedelta(days=1), time(), tzinfo=ZoneInfo(time_zone)
        )
        return Observation(
            values, Availability.RECONSTRUCTED, (next_day + RESULT_KNOWN_AFTER).astimezone(UTC), "end of day + 3 h"
        )
    return Observation(values, Availability.UNKNOWN, None, "no kick-off date")


# ---- storing versions ----


def record_facts(
    connection: Connection,
    result: ImportResult,
    table: FactTable,
    revision: Revision,
    season_id: int,
    observations: Mapping[int, Observation],
) -> None:
    """Stores what the revision says about each fixture (id -> observation), as described above."""
    latest: dict[int, dict[str, Any]] = {}  # this source's newest version of each fixture
    accepted: dict[int, dict[str, Any]] = {}
    columns = ", ".join(table.columns)
    existing = connection.execute(
        text(
            f"SELECT fixture_id, source_id, accepted, {columns} FROM {table.name} "  # noqa: S608 - module constants
            "WHERE fixture_id = ANY(:ids) ORDER BY id"
        ),
        {"ids": list(observations)},
    )
    for row in existing.mappings():
        values = {column: row[column] for column in table.columns}
        if row["source_id"] == revision.source_id:
            latest[row["fixture_id"]] = {"accepted": row["accepted"], "values": values}
        if row["accepted"]:
            accepted[row["fixture_id"]] = values

    versions, issues = [], []
    for fixture_id, observation in observations.items():
        before = latest.get(fixture_id)
        if before is not None and before["values"] == observation.values:
            result.unchanged += 1
            continue
        current = accepted.get(fixture_id)
        first_statement = current is None and revision.may_be_accepted
        is_accepted = first_statement if before is None else before["accepted"]
        version = observation
        if before is not None and before["values"].get("outcome") != "not_reported":
            changes = _differences(before["values"], observation.values)
            issues.append(_issue(fixture_id, "correction", f"{table.name}: {changes}"))
            result.changes.append(f"correction of fixture {fixture_id}: {changes}")
            version = Observation(
                observation.values, Availability.VERIFIED, revision.retrieved_at, "correction seen in this revision"
            )
        if not is_accepted and current is not None and (against := _contradictions(table, current, observation)):
            changes = _differences(current, against)
            issues.append(_issue(fixture_id, "conflict", f"{table.name}: {revision.source_key} says {changes}"))
            result.changes.append(f"conflict on fixture {fixture_id}: {revision.source_key} says {changes}")
        issues += [_issue(fixture_id, kind, detail) for kind, detail in _gaps(observation.values) if is_accepted]
        versions.append(
            {
                "fixture_id": fixture_id,
                "source_id": revision.source_id,
                "source_revision_id": revision.id,
                "accepted": is_accepted,
                **version.values,
                "availability": version.availability.value,
                "available_at": version.available_at,
                "availability_basis": version.basis,
            }
        )
        if before is not None and before["values"].get("outcome") == "not_reported" and is_accepted:
            _resolve_missing_score(connection, result, fixture_id, revision)
    insert_rows(connection, result, table.name, versions)
    insert_rows(
        connection,
        result,
        "data_issues",
        [{"season_id": season_id, "source_revision_id": revision.id, **issue} for issue in issues],
    )


def _issue(fixture_id: int, kind: str, detail: str) -> dict[str, Any]:
    return {"fixture_id": fixture_id, "kind": kind, "detail": detail}


def _differences(before: Mapping[str, Any], after: Mapping[str, Any]) -> str:
    return ", ".join(f"{name} {before[name]} -> {after[name]}" for name in after if before[name] != after[name])


def _contradictions(table: FactTable, current: Mapping[str, Any], other: Observation) -> dict[str, Any]:
    """Where both sources state a value and it differs. Saying nothing contradicts nothing."""
    if "not_reported" in (current.get("outcome"), other.values.get("outcome")):
        return {}
    return {
        name: other.values[name]
        for name in table.comparable
        if current[name] is not None and other.values[name] is not None and current[name] != other.values[name]
    }


def _gaps(values: Mapping[str, Any]) -> list[tuple[str, str]]:
    match values.get("outcome"):
        case "not_reported":
            return [("missing_score", "The source lists the match without a score or a status")]
        case "cancelled":
            return [("cancelled", "The source marks the match as cancelled, without a reason")]
        case "awarded":
            return [
                ("awarded", "The score was awarded. The source has neither the date of the decision nor a played score")
            ]
    return []


def _resolve_missing_score(connection: Connection, result: ImportResult, fixture_id: int, revision: Revision) -> None:
    updated = connection.execute(
        text("""
            UPDATE data_issues SET resolved_at = now(), resolution = :resolution
            WHERE fixture_id = :fixture_id AND kind = 'missing_score' AND resolved_at IS NULL
        """),
        {"fixture_id": fixture_id, "resolution": f"Stated by source revision {revision.id}"},
    )
    result.updated += updated.rowcount


def insert_rows(
    connection: Connection, result: ImportResult, table: LiteralString, rows: Sequence[dict[str, Any]]
) -> None:
    """Inserts rows with the same keys. Table and column names come from this package's code."""
    if not rows:
        return
    names = list(rows[0])
    statement = f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join(f':{name}' for name in names)})"  # noqa: S608
    connection.execute(text(statement), list(rows))
    result.inserted += len(rows)
    result.inserted_by_table[table] += len(rows)


# ---- what was known at a moment ----

_COLUMNS: Final = (
    "f.id AS fixture_id, st.key AS stage, f.home_team_id, f.away_team_id, "
    "s.kickoff_at, s.kickoff_date, r.outcome, r.half_time_home, r.half_time_away, r.full_time_home, r.full_time_away, "
    "r.extra_time_home, r.extra_time_away, r.penalties_home, r.penalties_away"
)


def _newest(table: LiteralString, condition: LiteralString) -> str:
    return (
        f"SELECT DISTINCT ON (fact.fixture_id) fact.* FROM {table} fact "  # noqa: S608 - module constants
        f"WHERE fact.accepted AND {condition} ORDER BY fact.fixture_id, fact.id DESC"
    )


def _season_query(condition: LiteralString) -> str:
    return f"""
        SELECT {_COLUMNS} FROM fixtures f
        JOIN stages st ON st.id = f.stage_id
        JOIN seasons se ON se.id = f.season_id
        JOIN competitions c ON c.id = se.competition_id
        JOIN ({_newest("fixture_schedules", condition)}) s ON s.fixture_id = f.id
        LEFT JOIN ({_newest("fixture_results", condition)}) r ON r.fixture_id = f.id
        WHERE c.key = :competition AND se.start_year = :start_year
        ORDER BY s.kickoff_date, s.kickoff_at, f.id
    """  # noqa: S608 - module constants


_AS_OF: Final = text(_season_query(AVAILABLE_FACT))
_CURRENT: Final = text(_season_query("TRUE"))


def season_fixtures_as_of(
    connection: Connection, competition: str, start_year: int, *, as_of: datetime, mode: QueryMode
) -> list[dict[str, Any]]:
    """The fixtures whose schedule was known at that moment, with their result if that was known too."""
    parameters = {"competition": competition, "start_year": start_year} | as_of_parameters(as_of, mode)
    return [dict(row) for row in connection.execute(_AS_OF, parameters).mappings()]


def current_season_fixtures(connection: Connection, competition: str, start_year: int) -> list[dict[str, Any]]:
    """Today's accepted data, whatever is known about its timing. Never for a forecast of the past."""
    parameters = {"competition": competition, "start_year": start_year}
    return [dict(row) for row in connection.execute(_CURRENT, parameters).mappings()]
