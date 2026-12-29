"""Writes app/canonical/decisions.py to the development database.

Run from backend/ (settings from backend/.env, APP_ENV=development), after import_openfootball,
because a decision refers to teams and matches:

    uv run --locked python -m app.canonical.load_decisions            # dry run: shows the changes
    uv run --locked python -m app.canonical.load_decisions --apply

Repeating it changes nothing. As with the reference data, a value that differs is updated and listed,
and a stored decision that decisions.py no longer has stops the import.
"""

import argparse
import sys
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from typing import Any, Final, TextIO
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.canonical.availability import Availability
from app.canonical.command import run_command
from app.canonical.decisions import ALL_DECISIONS, Decisions, MatchEvents, MissingMatch, Report, Ruling, Team
from app.canonical.fixtures import RESULT, Revision, record_facts, result_observation, schedule_observation
from app.canonical.identity import TeamReference, resolve_team
from app.canonical.ingestion import ImportResult, IngestionError, run_import
from app.canonical.load_reference import SOURCE, refuse_unexpected, save_row
from app.canonical.openfootball import SOURCE as OPENFOOTBALL
from app.canonical.sources import Operation, require_permission
from app.config import Settings
from app.db.engine import Database

JOB: Final = "decisions"
UEFA: Final = "uefa"  # its two results are evidence only; see its permissions in reference.py

_EVENTS: Final = text("SELECT fixture_id, event FROM fixture_events")

_STAGE: Final = text("""
    SELECT st.id, st.season_id, c.time_zone FROM stages st
    JOIN seasons s ON s.id = st.season_id JOIN competitions c ON c.id = s.competition_id
    WHERE c.key = :competition AND s.start_year = :start_year AND st.key = :stage
""")


def load_decisions(
    database: Database | Connection, *, apply: bool, decisions: Decisions = ALL_DECISIONS
) -> ImportResult:
    def work(connection: Connection, result: ImportResult) -> None:
        _load(connection, result, decisions)

    return run_import(database, work, source=SOURCE, job=JOB, scope="all", apply=apply)


def _load(connection: Connection, result: ImportResult, decisions: Decisions) -> None:
    points = set()
    for decision in decisions.points:
        stage_id, season_id, zone = _stage(connection, decision.competition, decision.start_year, "regular-season")
        key = {
            "stage_id": stage_id,
            "team_id": _team(connection, season_id, decision.team),
            "decided_on": decision.decided_on,
        }
        values = {
            "season_id": season_id,
            "points": decision.points,
            "announced_on": decision.announced_on,
            "effective_on": decision.announced_on,
            "decided_by": decision.decided_by,
            "reason": decision.reason,
            "status": decision.status,
            "reference_url": decision.reference_url,
            **_known_from(decision.announced_on, zone),
        }
        points.add(save_row(connection, result, "standings_adjustments", key, values, returning="id"))
    refuse_unexpected(connection, "standings_adjustments", "id", {}, points)

    rulings = set()
    for ruling in decisions.rulings:
        stage_id, season_id, zone = _stage(connection, ruling.competition, ruling.start_year, "regular-season")
        fixture_id = _fixture(connection, stage_id, season_id, ruling)
        home, away = ruling.score if ruling.score is not None else (None, None)
        before_home, before_away = ruling.before if ruling.before is not None else (None, None)
        values = {
            "decision": ruling.decision,
            "home_goals": home,
            "away_goals": away,
            "before_home": before_home,
            "before_away": before_away,
            "announced_on": ruling.announced_on,
            "decided_by": ruling.decided_by,
            "reason": ruling.reason,
            "status": ruling.status,
            "reference_url": ruling.reference_url,
            **_known_from(ruling.announced_on, zone),
        }
        key = {"fixture_id": fixture_id, "decided_on": ruling.decided_on}
        rulings.add(save_row(connection, result, "fixture_rulings", key, values, returning="id"))
        if ruling.score is not None:
            _resolve(connection, result, ("awarded", "cancelled"), f"{ruling.decided_by}, {ruling.decided_on}",
                     season_id=season_id, fixture_id=fixture_id)  # fmt: skip
    refuse_unexpected(connection, "fixture_rulings", "id", {}, rulings)

    grouped = set()
    for groups in decisions.groups:
        stage_id, season_id, zone = _stage(connection, groups.competition, groups.start_year, groups.stage)
        for label, teams in groups.teams.items():
            for team in teams:
                key = {"stage_id": stage_id, "team_id": _team(connection, season_id, team)}
                values = {
                    "season_id": season_id,
                    "group_label": label,
                    "status": "official",
                    "reference_url": groups.reference_url,
                    **_known_from(groups.announced_on, zone),
                }
                grouped.add(save_row(connection, result, "stage_groups", key, values))
        _resolve(
            connection, result, ("group_not_stated",), "Groups entered from the official draw", season_id=season_id
        )
    refuse_unexpected(connection, "stage_groups", "stage_id", {}, grouped)

    if decisions.reports:
        require_permission(connection, Operation.STORE, [UEFA])
    for report in decisions.reports:
        _record_report(connection, result, report)

    events: set[tuple[int, str]] = set()
    for match in decisions.events:
        events |= _record_events(connection, result, match)
    stored = {(row.fixture_id, row.event) for row in connection.execute(_EVENTS)}
    if stored - events:
        raise IngestionError("fixture_events holds rows that decisions.py does not have: review them")

    for missing in decisions.missing_matches:
        _record_missing(connection, result, missing)


def _known_from(announced_on: date, zone: str) -> dict[str, Any]:
    """The end of the day: the hour is rarely documented, and a match of that day must not see it."""
    return {
        "availability": Availability.VERIFIED.value,
        "available_at": datetime.combine(announced_on + timedelta(days=1), time(), tzinfo=ZoneInfo(zone)),
        "availability_basis": "end of the day of publication",
    }


def _stage(connection: Connection, competition: str, start_year: int, stage: str) -> tuple[int, int, str]:
    row = connection.execute(
        _STAGE, {"competition": competition, "start_year": start_year, "stage": stage}
    ).one_or_none()
    if row is None:
        raise IngestionError(f"{competition} {start_year} is not in the reference data: run load_reference")
    return row.id, row.season_id, row.time_zone


def _team(connection: Connection, season_id: int, team: Team) -> int:
    team_id = resolve_team(connection, TeamReference(OPENFOOTBALL, *team))
    takes_part = connection.execute(
        text("SELECT 1 FROM season_teams WHERE season_id = :season_id AND team_id = :team_id"),
        {"season_id": season_id, "team_id": team_id},
    ).first()
    if team_id is None or takes_part is None:
        raise IngestionError(f"{team[1]} ({team[0]}) is not in the season: run import_openfootball first")
    return team_id


def _record_report(connection: Connection, result: ImportResult, report: Report) -> None:
    stage_id, season_id, zone = _stage(connection, report.competition, report.start_year, report.stage)
    fixture_id = _fixture(connection, stage_id, season_id, report)
    kickoff = connection.execute(
        text("""
            SELECT kickoff_date, kickoff_time FROM fixture_schedules WHERE fixture_id = :id AND accepted
            ORDER BY id DESC LIMIT 1
        """),
        {"id": fixture_id},
    ).one()
    schedule = schedule_observation(
        day=kickoff.kickoff_date,
        clock=kickoff.kickoff_time,
        carried=False,
        time_zone=zone,
        round_label=None,
        matchday=None,
        group_label=None,
    )
    observation = result_observation(
        "played",
        schedule,
        time_zone=zone,
        half_time=report.half_time,
        full_time=report.full_time,
        extra_time=report.extra_time,
    )
    facts = (report.home, report.away, report.half_time, report.full_time, report.extra_time)
    revision = _entry_revision(connection, result, facts, report.reference_url, UEFA)
    record_facts(connection, result, RESULT, revision, season_id, {fixture_id: observation})
    decided = connection.execute(
        text("""
            UPDATE data_issues SET decision = :decision, decided_on = :decided_on
            WHERE source_revision_id = :revision AND kind = 'conflict' AND resolved_at IS NULL
              AND (decision, decided_on) IS DISTINCT FROM (:decision, :decided_on)
        """),
        {"decision": report.decision, "decided_on": report.decided_on, "revision": revision.id},
    )
    result.updated += decided.rowcount


def _entry_revision(
    connection: Connection, result: ImportResult, content: object, reference_url: str, source: str
) -> Revision:
    """The entry itself is the content: the page behind it is not kept."""
    digest = sha256(repr(content).encode()).hexdigest()
    parameters = {"source": source, "locator": reference_url, "sha256": digest}
    added = connection.execute(
        text("""
            INSERT INTO source_revisions (source_id, locator, revision, content_sha256, licence_name, retrieved_at)
            SELECT id, :locator, :sha256, :sha256, licence_name, now() FROM data_sources WHERE key = :source
            ON CONFLICT (source_id, locator, revision) DO NOTHING
        """),
        parameters,
    ).rowcount
    if added:
        result.inserted += 1
        result.inserted_by_table["source_revisions"] += 1
    row = connection.execute(
        text("""
            SELECT r.id, r.source_id, r.retrieved_at FROM source_revisions r JOIN data_sources d ON d.id = r.source_id
            WHERE d.key = :source AND r.locator = :locator AND r.revision = :sha256
        """),
        parameters,
    ).one()
    return Revision(row.id, row.source_id, source, reference_url, row.retrieved_at, may_be_accepted=False)


def _record_events(connection: Connection, result: ImportResult, match: MatchEvents) -> set[tuple[int, str]]:
    stage_id, season_id, zone = _stage(connection, match.competition, match.start_year, match.stage)
    fixture_id = _fixture(connection, stage_id, season_id, match)
    for event in match.events:
        event_at = None if event.clock is None else datetime.combine(event.day, event.clock, tzinfo=ZoneInfo(zone))
        end_of_day = datetime.combine(event.day + timedelta(days=1), time(), tzinfo=ZoneInfo(zone))
        values = {
            "event_date": event.day,
            "event_at": event_at,
            "note": event.note,
            "status": match.status,
            "reference_url": match.reference_url,
            "availability": Availability.RECONSTRUCTED.value,
            "available_at": event_at or end_of_day,
            "availability_basis": "the event itself" if event_at else "end of the day of the event",
        }
        save_row(connection, result, "fixture_events", {"fixture_id": fixture_id, "event": event.event}, values)
    return {(fixture_id, event.event) for event in match.events}


def _record_missing(connection: Connection, result: ImportResult, match: MissingMatch) -> None:
    _, season_id, _ = _stage(connection, match.competition, match.start_year, "regular-season")
    revision = _entry_revision(
        connection, result, (match.competition, match.start_year, match.detail), match.reference_url, SOURCE
    )
    key = {"season_id": season_id, "source_revision_id": revision.id, "kind": "missing_match"}
    values = {"detail": match.detail, "decision": match.decision, "decided_on": match.decided_on}
    save_row(connection, result, "data_issues", key, values, returning="id")


def _fixture(connection: Connection, stage_id: int, season_id: int, match: Ruling | Report | MatchEvents) -> int:
    home, away = (_team(connection, season_id, team) for team in (match.home, match.away))
    fixture_id: int | None = connection.execute(
        text("SELECT id FROM fixtures WHERE stage_id = :stage AND home_team_id = :home AND away_team_id = :away"),
        {"stage": stage_id, "home": home, "away": away},
    ).scalar_one_or_none()
    if fixture_id is None:
        raise IngestionError(f"{match.home[1]} v {match.away[1]} is not stored: run import_openfootball first")
    return fixture_id


def _resolve(
    connection: Connection,
    result: ImportResult,
    kinds: tuple[str, ...],
    resolution: str,
    *,
    season_id: int,
    fixture_id: int | None = None,
) -> None:
    updated = connection.execute(
        text("""
            UPDATE data_issues SET resolved_at = now(), resolution = :resolution
            WHERE season_id = :season_id AND fixture_id IS NOT DISTINCT FROM :fixture_id
              AND kind = ANY(:kinds) AND resolved_at IS NULL
        """),
        {"season_id": season_id, "fixture_id": fixture_id, "kinds": list(kinds), "resolution": resolution},
    )
    result.updated += updated.rowcount


def main(argv: Sequence[str] | None = None, *, settings: Settings | None = None, stdout: TextIO = sys.stdout) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.canonical.load_decisions", description=__doc__.split("\n")[0])
    parser.add_argument("--apply", action="store_true", help="write the changes (default: show them and roll back)")
    arguments = parser.parse_args(argv)
    return run_command(
        lambda database: load_decisions(database, apply=arguments.apply),
        apply=arguments.apply,
        settings=settings,
        stdout=stdout,
    )


if __name__ == "__main__":
    sys.exit(main())
