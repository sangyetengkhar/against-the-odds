"""Imports the historical fixtures and results of the manifest into the development database.

Run from backend/ (settings from backend/.env, APP_ENV=development), after load_reference:

    uv run --locked python -m app.canonical.import_openfootball --files <folder>            # dry run
    uv run --locked python -m app.canonical.import_openfootball --files <folder> --apply

The folder keeps the public files of the manifest. Missing ones are downloaded from GitHub at the pinned revision
(no account, no key); every file must have the manifest's checksum.

All files are imported in one transaction: either everything the manifest promises, or nothing.
Repeating the import changes nothing. An unknown team name, a missing fixture or any other
surprise stops it. A supplement (a second file of a season) must agree with the season's own file
on every other match, and only supplies the results that file lacks.
"""

import argparse
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time
from pathlib import Path
from typing import Any, Final, TextIO

import httpx2
from sqlalchemy import Connection, text

from app.canonical.availability import Availability
from app.canonical.command import run_command
from app.canonical.fixtures import RESULT, SCHEDULE, Revision, insert_rows, record_facts
from app.canonical.fixtures import result_observation as observe_result
from app.canonical.fixtures import schedule_observation as observe_schedule
from app.canonical.identity import LinkMethod, NameMethod, TeamReference, add_external_id, add_name, resolve_team
from app.canonical.ingestion import ImportResult, IngestionError, run_import
from app.canonical.openfootball import (
    SOURCE,
    SourceFile,
    SourceMatch,
    Supplement,
    collect_file,
    read_manifest,
    read_matches,
    read_supplements,
)
from app.canonical.sources import Operation, is_allowed, require_permission
from app.config import Settings
from app.db.engine import Database
from app.football.http import create_http_client

JOB: Final = "historical-fixtures"


@dataclass(frozen=True)
class _Season:
    id: int
    country_code: str | None
    time_zone: str
    starts_on: Any
    ends_on: Any
    stages: dict[str, int]


def import_openfootball(
    database: Database | Connection,
    files: Sequence[tuple[SourceFile, bytes]],
    *,
    apply: bool,
    teams: Mapping[str, Any] | None = None,
    supplements: Sequence[tuple[Supplement, bytes]] = (),
) -> ImportResult:
    def work(connection: Connection, result: ImportResult) -> None:
        require_permission(connection, Operation.STORE, [SOURCE])
        _save_teams(connection, result, teams if teams is not None else read_teams())
        seasons = [(file, _season(connection, file)) for file, _content in files]
        matches = [
            read_matches(file, content, season.country_code)
            for (file, content), (_file, season) in zip(files, seasons, strict=True)
        ]
        team_ids = _team_ids(connection, matches)
        for (file, season), season_matches in zip(seasons, matches, strict=True):
            _import_season(connection, result, file, season, season_matches, team_ids)
        for supplement, content in supplements:
            of_season = [
                (season, season_matches)
                for (file, season), season_matches in zip(seasons, matches, strict=True)
                if (file.competition, file.start_year) == (supplement.file.competition, supplement.file.start_year)
            ]
            if len(of_season) != 1:
                raise IngestionError(f"{supplement.file.locator} supplements a season that is not being imported")
            _import_supplement(connection, result, supplement, content, *of_season[0], team_ids)

    return run_import(database, work, source=SOURCE, job=JOB, scope=f"{len(files)} files", apply=apply)


def read_teams() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(
        Path(__file__).with_name("openfootball_teams.json").read_text(encoding="utf-8")
    )
    return document


def _save_teams(connection: Connection, result: ImportResult, document: Mapping[str, Any]) -> None:
    """The reviewed list of teams and their spellings. Only this list creates teams."""
    club_list = document["clubList"]
    for team in document["teams"]:
        references = [TeamReference(SOURCE, name["country"], name["name"]) for name in team["spellings"]]
        known = {resolve_team(connection, reference) for reference in references} - {None}
        if len(known) > 1:
            raise IngestionError(f"The spellings of {team['name']} belong to different teams: {sorted(known, key=str)}")
        team_id = known.pop() if known else None
        if team_id is None:
            team_id = connection.execute(
                text("INSERT INTO teams (name, country_code) VALUES (:name, :country) RETURNING id"),
                {"name": team["name"], "country": team["country"]},
            ).scalar_one()
            result.inserted += 1
            result.inserted_by_table["teams"] += 1
        for name, reference in zip(team["spellings"], references, strict=True):
            method = NameMethod(name["method"])
            evidence = name["evidence"]
            if method is NameMethod.SOURCE_LIST:
                evidence = f"{club_list['repository']}@{club_list['revision'][:12]} {evidence}"
            if add_name(connection, reference, team_id, method, evidence):
                result.inserted += 1
                result.inserted_by_table["team_names"] += 1
            else:
                result.unchanged += 1
        for source, identifier in team.get("identifiers", {}).items():
            if add_external_id(connection, source, identifier, team_id, LinkMethod.REVIEWED):
                result.inserted += 1
                result.inserted_by_table["team_external_ids"] += 1
            else:
                result.unchanged += 1


def _team_ids(connection: Connection, matches: Sequence[Sequence[SourceMatch]]) -> dict[tuple[str, str], int]:
    names = {team for season in matches for match in season for team in (match.home, match.away)}
    found = {name: resolve_team(connection, TeamReference(SOURCE, *name)) for name in sorted(names)}
    unknown = [f"{name} ({country})" for (country, name), team_id in found.items() if team_id is None]
    if unknown:
        raise IngestionError(f"Teams that need a decision in openfootball_teams.json: {', '.join(unknown)}")
    return {name: team_id for name, team_id in found.items() if team_id is not None}


def _season(connection: Connection, file: SourceFile) -> _Season:
    row = (
        connection.execute(
            text("""
                SELECT s.id, c.country_code, x.time_zone, s.starts_on, s.ends_on
                FROM seasons s JOIN competitions c ON c.id = s.competition_id
                JOIN competition_external_ids x ON x.competition_id = c.id
                JOIN data_sources d ON d.id = x.source_id
                WHERE c.key = :competition AND s.start_year = :start_year AND d.key = :source
            """),
            {"competition": file.competition, "start_year": file.start_year, "source": SOURCE},
        )
        .mappings()
        .one_or_none()
    )
    if row is None or row["time_zone"] is None:
        raise IngestionError(f"{file.competition} {file.start_year} is not in the reference data: run load_reference")
    stages = connection.execute(text("SELECT key, id FROM stages WHERE season_id = :id"), {"id": row["id"]})
    return _Season(**row, stages={key: stage_id for key, stage_id in stages})


def _import_season(
    connection: Connection,
    result: ImportResult,
    file: SourceFile,
    season: _Season,
    matches: Sequence[SourceMatch],
    team_ids: Mapping[tuple[str, str], int],
) -> None:
    outside = [match for match in matches if match.day and not season.starts_on <= match.day <= season.ends_on]
    if outside:
        raise IngestionError(f"{file.locator}: {len(outside)} matches are outside the season's dates")
    revision = _save_revision(connection, result, file)
    _save_participants(
        connection, result, file, season, revision, {team_ids[t] for m in matches for t in (m.home, m.away)}
    )

    keys = [(season.stages[match.stage], team_ids[match.home], team_ids[match.away]) for match in matches]
    fixture_ids = _save_fixtures(connection, result, file, season, keys)
    schedules, results = {}, {}
    for key, match in zip(keys, matches, strict=True):
        schedule = observe_schedule(
            day=match.day,
            clock=match.clock,
            carried=match.clock_carried,
            time_zone=season.time_zone,
            round_label=match.round_label,
            matchday=match.matchday,
            group_label=match.group_label,
        )
        schedules[fixture_ids[key]] = schedule
        results[fixture_ids[key]] = observe_result(
            match.outcome,
            schedule,
            time_zone=season.time_zone,
            half_time=match.half_time,
            full_time=match.full_time,
            extra_time=match.extra_time,
            penalties=match.penalties,
        )
    record_facts(connection, result, SCHEDULE, revision, season.id, schedules)
    record_facts(connection, result, RESULT, revision, season.id, results)
    if any(match.stage == "group-stage" and match.group_label is None for match in matches):
        _note_missing_groups(connection, result, season, revision)


def _import_supplement(
    connection: Connection,
    result: ImportResult,
    supplement: Supplement,
    content: bytes,
    season: _Season,
    season_matches: Sequence[SourceMatch],
    team_ids: Mapping[tuple[str, str], int],
) -> None:
    file = supplement.file
    known = {(match.home, match.away): match for match in season_matches}
    found = {(match.home, match.away): match for match in read_matches(file, content, season.country_code)}
    if set(found) != set(known):
        raise IngestionError(f"{file.locator} does not list the same matches as the season's own file")
    gaps = {teams for teams, match in known.items() if match.outcome == "not_reported"}
    for teams, match in known.items():
        same_score = (match.half_time, match.full_time) == (found[teams].half_time, found[teams].full_time)
        if match.day != found[teams].day or not (same_score or teams in gaps):
            raise IngestionError(f"{file.locator} contradicts the season's own file on {teams[0][1]} v {teams[1][1]}")
    if len(gaps) != supplement.supplies:
        raise IngestionError(
            f"{file.locator}: {len(gaps)} results are missing, the manifest says {supplement.supplies}"
        )

    revision = _save_revision(connection, result, file)
    stage = season.stages["regular-season"]
    fixture_ids = {
        (row.home_team_id, row.away_team_id): row.id
        for row in connection.execute(
            text("SELECT id, home_team_id, away_team_id FROM fixtures WHERE stage_id = :stage"), {"stage": stage}
        )
    }
    results = {}
    for home, away in gaps:
        match = known[home, away]
        schedule = observe_schedule(
            day=match.day,
            clock=match.clock,
            carried=match.clock_carried,
            time_zone=season.time_zone,
            round_label=match.round_label,
            matchday=match.matchday,
            group_label=match.group_label,
        )
        results[fixture_ids[team_ids[home], team_ids[away]]] = observe_result(
            found[home, away].outcome,
            schedule,
            time_zone=season.time_zone,
            half_time=found[home, away].half_time,
            full_time=found[home, away].full_time,
        )
    record_facts(connection, result, RESULT, revision, season.id, dict(sorted(results.items())))


def _save_revision(connection: Connection, result: ImportResult, file: SourceFile) -> Revision:
    parameters = {
        "source": SOURCE,
        "locator": file.locator,
        "revision": file.revision,
        "sha256": file.sha256,
        "committed_at": file.committed_at,
    }
    added = connection.execute(
        text("""
            INSERT INTO source_revisions
              (source_id, locator, revision, content_sha256, licence_name, source_timestamp, retrieved_at)
            SELECT id, :locator, :revision, :sha256, licence_name, :committed_at, now()
            FROM data_sources WHERE key = :source
            ON CONFLICT (source_id, locator, revision) DO NOTHING
        """),
        parameters,
    ).rowcount
    result.inserted += added
    result.inserted_by_table["source_revisions"] += added
    row = connection.execute(
        text("""
            SELECT r.id, r.source_id, r.content_sha256, r.retrieved_at
            FROM source_revisions r JOIN data_sources d ON d.id = r.source_id
            WHERE d.key = :source AND r.locator = :locator AND r.revision = :revision
        """),
        parameters,
    ).one()
    if row.content_sha256 != file.sha256:
        raise IngestionError(f"{file.locator} was stored with other content for the same revision")
    accepted = all(is_allowed(connection, operation, SOURCE) for operation in (Operation.DISPLAY, Operation.DERIVE))
    return Revision(row.id, row.source_id, SOURCE, file.locator, row.retrieved_at, accepted)


def _save_participants(
    connection: Connection,
    result: ImportResult,
    file: SourceFile,
    season: _Season,
    revision: Revision,
    teams: set[int],
) -> None:
    stored = set(
        connection.execute(text("SELECT team_id FROM season_teams WHERE season_id = :id"), {"id": season.id}).scalars()
    )
    if stored - teams:
        raise IngestionError(f"{file.locator} lacks {len(stored - teams)} teams that were stored for the season")
    rows = [
        {
            "season_id": season.id,
            "team_id": team_id,
            "source_id": revision.source_id,
            "source_revision_id": revision.id,
            "availability": Availability.RECONSTRUCTED.value,
            "available_at": datetime.combine(season.starts_on, time(), tzinfo=UTC),
            "availability_basis": "first day of the season",
        }
        for team_id in sorted(teams - stored)
    ]
    insert_rows(connection, result, "season_teams", rows)
    result.unchanged += len(stored)


def _save_fixtures(
    connection: Connection,
    result: ImportResult,
    file: SourceFile,
    season: _Season,
    keys: Sequence[tuple[int, int, int]],
) -> dict[tuple[int, int, int], int]:
    def stored() -> dict[tuple[int, int, int], int]:
        rows = connection.execute(
            text("SELECT id, stage_id, home_team_id, away_team_id FROM fixtures WHERE season_id = :id"),
            {"id": season.id},
        )
        return {(row.stage_id, row.home_team_id, row.away_team_id): row.id for row in rows}

    before = stored()
    if missing := set(before) - set(keys):
        raise IngestionError(f"{file.locator} lacks {len(missing)} fixtures that were stored for the season")
    new = [
        {"season_id": season.id, "stage_id": stage, "home_team_id": home, "away_team_id": away}
        for stage, home, away in keys
        if (stage, home, away) not in before
    ]
    insert_rows(connection, result, "fixtures", new)
    result.unchanged += len(before)
    return stored() if new else before


def _note_missing_groups(connection: Connection, result: ImportResult, season: _Season, revision: Revision) -> None:
    exists = connection.execute(
        text("SELECT 1 FROM data_issues WHERE season_id = :id AND kind = 'group_not_stated'"), {"id": season.id}
    ).first()
    if exists is None:
        detail = "The source lists the group matches by matchday, without the group"
        issue = {
            "season_id": season.id,
            "source_revision_id": revision.id,
            "kind": "group_not_stated",
            "detail": detail,
        }
        insert_rows(connection, result, "data_issues", [issue])


# ---- the command ----


def _downloader(client: httpx2.Client) -> Callable[[str], bytes]:
    def download(url: str) -> bytes:
        try:
            response = client.get(url)
        except httpx2.HTTPError as error:
            raise IngestionError(f"{url} could not be downloaded ({type(error).__name__})") from None
        if response.status_code != httpx2.codes.OK:
            raise IngestionError(f"{url} returned HTTP {response.status_code}")
        return response.content

    return download


def main(argv: Sequence[str] | None = None, *, settings: Settings | None = None, stdout: TextIO = sys.stdout) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.canonical.import_openfootball", description=__doc__.split("\n")[0]
    )
    parser.add_argument("--files", type=Path, required=True, help="folder that keeps the downloaded source files")
    parser.add_argument("--apply", action="store_true", help="write the changes (default: show them and roll back)")
    arguments = parser.parse_args(argv)

    def work(database: Database) -> ImportResult:
        with database.connect() as connection:
            require_permission(connection, Operation.COLLECT, [SOURCE])
        with create_http_client() as client:
            download = _downloader(client)
            files = [(file, collect_file(file, arguments.files, download)) for file in read_manifest()]
            supplements = [
                (supplement, collect_file(supplement.file, arguments.files, download))
                for supplement in read_supplements()
            ]
        return import_openfootball(database, files, supplements=supplements, apply=arguments.apply)

    return run_command(work, apply=arguments.apply, settings=settings, stdout=stdout)


if __name__ == "__main__":
    sys.exit(main())
