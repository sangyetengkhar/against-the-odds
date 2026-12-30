"""Versions of a fixture's schedule and result: how they are stored, and what was known when.

Schedule and result are separate facts because they become known at different times. Each is a
list of versions that only grows:

- The first file to state a fact gives the accepted version, if its source may be shown and used
  for forecasts. A different value in a later revision of that file is a correction: a new version,
  known only from when we saw it, and a recorded issue.
- Another file never replaces it, whether from the same source or not. Its versions are kept
  beside it, not accepted, and a difference is recorded as a conflict for a person to decide.
- One exception: a file may supply a score that the accepted version reports as missing.

Reading them back (season_fixtures_as_of) also applies the rulings known at that moment. `disputed`
marks a match with an open conflict. It says something about our data, not about what was known then.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from typing import Any, Final, LiteralString
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, TextClause, text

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
    locator: str  # the file or endpoint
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
    latest: dict[int, dict[str, Any]] = {}  # this file's newest version of each fixture
    accepted: dict[int, dict[str, Any]] = {}
    accepted_from: dict[int, tuple[int, str]] = {}
    this_file = (revision.source_id, revision.locator)
    columns = ", ".join(f"v.{column}" for column in table.columns)
    existing = connection.execute(
        text(
            f"SELECT v.fixture_id, v.source_id, r.locator, v.accepted, {columns} FROM {table.name} v "  # noqa: S608
            "JOIN source_revisions r ON r.id = v.source_revision_id WHERE v.fixture_id = ANY(:ids) ORDER BY v.id"
        ),
        {"ids": list(observations)},
    )
    for row in existing.mappings():
        values = {column: row[column] for column in table.columns}
        if (row["source_id"], row["locator"]) == this_file:
            latest[row["fixture_id"]] = {"accepted": row["accepted"], "values": values}
        if row["accepted"]:
            accepted[row["fixture_id"]] = values
            accepted_from[row["fixture_id"]] = (row["source_id"], row["locator"])

    versions, issues = [], []
    for fixture_id, observation in observations.items():
        before = latest.get(fixture_id)
        if before is not None and before["values"] == observation.values:
            result.unchanged += 1
            continue
        current = accepted.get(fixture_id)
        missing = current is None or current.get("outcome") == "not_reported"
        is_accepted = accepted_from.get(fixture_id) == this_file or (missing and revision.may_be_accepted)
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
        if current is not None and missing and is_accepted:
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
    "f.id AS fixture_id, c.key AS competition, se.start_year, st.id AS stage_id, st.key AS stage, "
    "f.home_team_id, f.away_team_id, s.kickoff_at, s.kickoff_date, s.kickoff_precision, s.group_label, "
    "s.availability AS schedule_availability, s.availability_basis AS schedule_basis, ds.key AS schedule_source, "
    "r.availability AS result_availability, r.availability_basis AS result_known_basis, dr.key AS result_source, "
    "r.outcome, "
    "r.half_time_home, r.half_time_away, r.full_time_home, r.full_time_away, "
    "r.extra_time_home, r.extra_time_away, r.penalties_home, r.penalties_away, "
    "EXISTS (SELECT 1 FROM data_issues i WHERE i.fixture_id = f.id AND i.kind = 'conflict' AND i.resolved_at IS NULL)"
    " AS disputed"
)
_SCORES: Final = _RESULT_COLUMNS[1:]


class ResultBasis(StrEnum):
    """Why a match has its result at that moment."""

    SOURCE = "source"  # as the data source states it
    RULING = "ruling"  # set or confirmed by a decision
    BEFORE_RULING = "before_ruling"  # the score that counted until a later decision
    AWAITING_RULING = "awaiting_ruling"  # no result: abandoned, and the decision was not known yet


class HalfTimeBasis(StrEnum):
    STATED = "stated"
    GOALLESS_MATCH = "goalless_match"  # derived: 0-0 after 90 minutes was 0-0 after 45


def _newest(table: LiteralString, condition: LiteralString) -> str:
    return (
        f"LATERAL (SELECT * FROM {table} fact WHERE fact.fixture_id = f.id "  # noqa: S608 - module constants
        f"AND fact.accepted AND {condition} ORDER BY fact.id DESC LIMIT 1)"
    )


_OF_SEASON: Final[LiteralString] = "c.key = :competition AND se.start_year = :start_year"
_OF_TEAM: Final[LiteralString] = "(f.home_team_id = :team_id OR f.away_team_id = :team_id)"


def _fixtures_query(condition: LiteralString, scope: LiteralString) -> str:
    return f"""
        SELECT {_COLUMNS} FROM fixtures f
        JOIN stages st ON st.id = f.stage_id
        JOIN seasons se ON se.id = f.season_id
        JOIN competitions c ON c.id = se.competition_id
        LEFT JOIN {_newest("fixture_schedules", condition)} s ON TRUE
        LEFT JOIN {_newest("fixture_results", condition)} r ON TRUE
        LEFT JOIN data_sources ds ON ds.id = s.source_id
        LEFT JOIN data_sources dr ON dr.id = r.source_id
        WHERE {scope}
        ORDER BY s.kickoff_date, s.kickoff_at, f.id
    """  # noqa: S608 - module constants


def _rulings_query(condition: LiteralString, scope: LiteralString) -> str:
    return f"""
        SELECT fact.*, coalesce({condition}, FALSE) AS known FROM fixture_rulings fact
        JOIN fixtures f ON f.id = fact.fixture_id
        JOIN seasons se ON se.id = f.season_id
        JOIN competitions c ON c.id = se.competition_id
        WHERE {scope}
        ORDER BY fact.decided_on
    """  # noqa: S608 - module constants


def _queries(condition: LiteralString, scope: LiteralString) -> tuple[TextClause, TextClause]:
    return text(_fixtures_query(condition, scope)), text(_rulings_query(condition, scope))


_AS_OF: Final = _queries(AVAILABLE_FACT, _OF_SEASON)
_TEAM_AS_OF: Final = _queries(AVAILABLE_FACT, _OF_TEAM)
_CURRENT: Final = _queries("TRUE", _OF_SEASON)
_TODAY: Final = text(f"""
    SELECT f.id AS fixture_id, c.key AS competition, se.start_year, st.id AS stage_id, st.key AS stage,
           f.home_team_id, f.away_team_id, s.kickoff_at, s.kickoff_date
    FROM fixtures f
    JOIN stages st ON st.id = f.stage_id
    JOIN seasons se ON se.id = f.season_id
    JOIN competitions c ON c.id = se.competition_id
    LEFT JOIN {_newest("fixture_schedules", "TRUE")} s ON TRUE
    WHERE f.id = :fixture_id
""")  # noqa: S608 - module constants


def season_fixtures_as_of(
    connection: Connection, competition: str, start_year: int, *, as_of: datetime, mode: QueryMode
) -> list[dict[str, Any]]:
    """The fixtures whose schedule or result was known at that moment, with the result if it was."""
    parameters = {"competition": competition, "start_year": start_year} | as_of_parameters(as_of, mode)
    return _fixtures(connection, _AS_OF, parameters, may_use_reconstructed=mode is QueryMode.RECONSTRUCTED, as_of=as_of)


def team_fixtures_as_of(
    connection: Connection, team_id: int, *, as_of: datetime, mode: QueryMode
) -> list[dict[str, Any]]:
    """The same for one team, in every competition and season, oldest first."""
    parameters = {"team_id": team_id} | as_of_parameters(as_of, mode)
    return _fixtures(
        connection, _TEAM_AS_OF, parameters, may_use_reconstructed=mode is QueryMode.RECONSTRUCTED, as_of=as_of
    )


def fixture_today(connection: Connection, fixture_id: int) -> dict[str, Any]:
    """Which match this is and when it was played, without its result. The date is the final one: it
    identifies the match and refuses a cutoff after it, but was not necessarily known before."""
    return dict(connection.execute(_TODAY, {"fixture_id": fixture_id}).mappings().one())


def current_season_fixtures(connection: Connection, competition: str, start_year: int) -> list[dict[str, Any]]:
    """Today's accepted data, whatever is known about its timing. Never for a forecast of the past."""
    parameters = {"competition": competition, "start_year": start_year}
    return _fixtures(connection, _CURRENT, parameters, may_use_reconstructed=True, as_of=datetime.now(UTC))


def _fixtures(
    connection: Connection,
    queries: tuple[TextClause, TextClause],
    parameters: dict[str, Any],
    *,
    may_use_reconstructed: bool,
    as_of: datetime,
) -> list[dict[str, Any]]:
    season, ruled = queries
    rulings: dict[int, list[dict[str, Any]]] = {}
    for ruling in connection.execute(ruled, parameters).mappings():
        rulings.setdefault(ruling["fixture_id"], []).append(dict(ruling))
    found = []
    for row in connection.execute(season, parameters).mappings():
        due = result_due(row["kickoff_at"], row["kickoff_date"], as_of)
        fixture = fixture_as_known(
            dict(row), rulings.get(row["fixture_id"], []), due=due, may_use_reconstructed=may_use_reconstructed
        )
        if fixture is not None:
            found.append(fixture)
    return found


def fixture_as_known(
    row: Mapping[str, Any], rulings: Sequence[Mapping[str, Any]], *, due: bool, may_use_reconstructed: bool
) -> dict[str, Any] | None:
    """The match from the versions known at a moment, all its rulings (each says if it was `known`), and whether a
    result was due by then. None if nothing about it was known."""
    fixture: dict[str, Any] = {
        **row,
        "result_basis": None if row["outcome"] is None else ResultBasis.SOURCE,
        "result_due": due,
    }
    if rulings:
        _apply_rulings(fixture, rulings, played=may_use_reconstructed and due)
    if fixture["kickoff_date"] is None and fixture["outcome"] is None:
        return None
    return _with_half_time(fixture)


def result_due(kickoff_at: datetime | None, kickoff_date: date | None, as_of: datetime) -> bool:
    """Whether a match with this schedule should have a result by then."""
    if kickoff_at is not None:
        return kickoff_at + RESULT_KNOWN_AFTER <= as_of
    if kickoff_date is None:
        return False
    return datetime.combine(kickoff_date + timedelta(days=1), time(), tzinfo=UTC) + RESULT_KNOWN_AFTER <= as_of


# Rulings, and the score before one, are entered by hand (decisions.py).
_ENTERED: Final = {"result_source": "project", "result_availability": Availability.RECONSTRUCTED.value}


def _apply_rulings(fixture: dict[str, Any], rulings: Sequence[Mapping[str, Any]], *, played: bool) -> None:
    """The newest known decision sets the result. Before the first one, only the score on the pitch
    counts: the source's result already contains the decision."""
    known = [ruling for ruling in rulings if ruling["known"]]
    if known and known[-1]["decision"] == "annulled":
        return  # the match is played as any other
    if not known and rulings[-1]["decision"] == "annulled":
        return  # decided and annulled later; neither was known, nor is the source's result affected
    fixture.update(dict.fromkeys(_SCORES), outcome=None, result_basis=None)
    fixture.update(result_availability=None, result_known_basis=None, result_source=None)
    if known:
        score, outcome, basis = ("home_goals", "away_goals"), known[-1]["decision"], ResultBasis.RULING
    else:
        score, outcome, basis = ("before_home", "before_away"), "played", ResultBasis.BEFORE_RULING
    values = (known or rulings)[-1]
    if values[score[0]] is None and played:
        fixture["result_basis"] = ResultBasis.AWAITING_RULING
        fixture |= _ENTERED | {"result_known_basis": "kick-off + 3 h"}
    elif known or played:
        fixture.update(
            outcome=outcome, result_basis=basis, full_time_home=values[score[0]], full_time_away=values[score[1]]
        )
        fixture |= _ENTERED | {"result_known_basis": "kick-off + 3 h"}
        if known:
            fixture.update(result_availability=values["availability"], result_known_basis=values["availability_basis"])


def _with_half_time(fixture: dict[str, Any]) -> dict[str, Any]:
    """The stored version keeps the half-time score exactly as the source states it, or not at all. Only
    a normally played goalless match implies one, and the basis says that it was derived."""
    basis = None
    if fixture["half_time_home"] is not None:
        basis = HalfTimeBasis.STATED
    elif (
        fixture["outcome"] == "played"
        and fixture["result_basis"] is ResultBasis.SOURCE
        and (fixture["full_time_home"], fixture["full_time_away"]) == (0, 0)
    ):
        fixture["half_time_home"] = fixture["half_time_away"] = 0
        basis = HalfTimeBasis.GOALLESS_MATCH
    return fixture | {"half_time_basis": basis}
