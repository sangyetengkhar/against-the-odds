"""Imports managers and grounds from a Wikidata snapshot into the development database.

Run from backend/ (settings from backend/.env, APP_ENV=development), after import_openfootball:

    uv run --locked python -m app.canonical.import_wikidata --snapshot <file>            # dry run
    uv run --locked python -m app.canonical.import_wikidata --snapshot <file> --apply

The file must have the checksum of the review list. Everything is imported in one transaction, and
repeating it changes nothing. People and grounds are identified by their Wikidata item only: two items
with the same name stay two, and a merged item stops the import.

A coach that only the coach's own page links with the club is used only if the review accepts the
statement. Such pages also list assistants, and many were never closed.
"""

import argparse
import sys
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, time
from pathlib import Path
from typing import Any, Final, LiteralString, TextIO

from sqlalchemy import Connection, text

from app.canonical.availability import Availability
from app.canonical.command import run_command
from app.canonical.fixtures import insert_rows
from app.canonical.identity import LinkMethod, add_external_id
from app.canonical.ingestion import ImportResult, IngestionError, run_import
from app.canonical.load_reference import save_row
from app.canonical.sources import Operation, require_permission
from app.canonical.spells import (
    APPOINTMENTS,
    TEAM_VENUES,
    SpellStatement,
    dates,
    end_of,
    group,
    preferred,
    record_spells,
)
from app.canonical.wikidata import (
    CAPACITY,
    COORDINATES,
    LOCATION,
    OFFICIAL_NAME,
    OPENED,
    POINT_IN_TIME,
    SOURCE,
    DateRange,
    Item,
    Period,
    Snapshot,
    Statement,
    coaching_statements,
    date_range,
    ground_statements,
    load_snapshot,
    period,
    values,
)
from app.canonical.wikidata_review import FIRST_DAY, LAST_DAY, Review, TeamKey, read_review
from app.config import Settings
from app.db.engine import Database

JOB: Final = "managers-venues"
SNAPSHOT: Final = "snapshot"  # the locator of the snapshot itself among the source revisions


def import_wikidata(
    database: Database | Connection, snapshot: Snapshot, review: Review, *, apply: bool
) -> ImportResult:
    def work(connection: Connection, result: ImportResult) -> None:
        require_permission(connection, Operation.STORE, [SOURCE])
        _Import(connection, result, snapshot, review).run()

    return run_import(
        database, work, source=SOURCE, job=JOB, scope=f"snapshot {snapshot.retrieved_at.isoformat()}", apply=apply
    )


class _Import:
    def __init__(self, connection: Connection, result: ImportResult, snapshot: Snapshot, review: Review) -> None:
        self.connection = connection
        self.result = result
        self.snapshot = snapshot
        self.review = review
        self.source_id, self.licence = connection.execute(
            text("SELECT id, licence_name FROM data_sources WHERE key = :key"), {"key": SOURCE}
        ).one()
        self.revisions: dict[str, int] = {}
        self.observed_before: datetime | None = None

    def run(self) -> None:
        self._save_snapshot()
        teams = self._link_teams()
        team_of = {self.review.teams[key]: team_id for key, team_id in teams.items()}
        managers = self._save_appointments(team_of)
        venues = self._save_identities("venue", sorted(self.review.grounds | self._stated_grounds().keys()))
        for item, venue_id in venues.items():
            self._save_venue(self.snapshot.item(item), venue_id)
        self._save_team_venues(teams, team_of, venues)
        self._save_checks(teams, venues)
        self._save_finals(venues)
        self._note_moved_matches(teams)
        self.result.changes.append(f"{len(managers)} managers, {len(venues)} grounds")

    # ---- provenance ----

    def _save_snapshot(self) -> None:
        """The snapshot has a revision of its own: its time separates news from corrections."""
        newest = self.connection.execute(
            text("""
                SELECT max(retrieved_at) FILTER (WHERE retrieved_at < :now) AS before, max(retrieved_at) AS newest
                FROM source_revisions WHERE source_id = :source_id AND locator = :locator
            """),
            {"now": self.snapshot.retrieved_at, "source_id": self.source_id, "locator": SNAPSHOT},
        ).one()
        if newest.newest is not None and newest.newest > self.snapshot.retrieved_at:
            raise IngestionError("A newer snapshot was imported already")
        self.observed_before = newest.before
        self.revisions[SNAPSHOT] = self._save_revision(
            SNAPSHOT, self.snapshot.retrieved_at.isoformat(), self.review.snapshot_sha256, self.snapshot.retrieved_at
        )

    def _revision(self, item: Item) -> int:
        if item.id not in self.revisions:
            self.revisions[item.id] = self._save_revision(item.id, str(item.revision), item.sha256, item.modified)
        return self.revisions[item.id]

    def _save_revision(self, locator: str, revision: str, sha256: str, modified: datetime) -> int:
        """Keeps the first copy of an item's revision: a later snapshot that finds it unchanged adds nothing."""
        key = {"source_id": self.source_id, "locator": locator, "revision": revision}
        found = self.connection.execute(
            text("""
                SELECT id, content_sha256 FROM source_revisions
                WHERE source_id = :source_id AND locator = :locator AND revision = :revision
            """),
            key,
        ).one_or_none()
        if found is not None:
            if found.content_sha256 != sha256:
                raise IngestionError(f"{locator} was stored with other content for the same revision")
            self.result.unchanged += 1
            return int(found.id)
        row = key | {
            "content_sha256": sha256,
            "licence_name": self.licence,
            "source_timestamp": modified,
            "retrieved_at": self.snapshot.retrieved_at,
        }
        insert_rows(self.connection, self.result, "source_revisions", [row])
        return self._save_revision_id(key)

    def _save_revision_id(self, key: Mapping[str, Any]) -> int:
        identifier: int = self.connection.execute(
            text("""
                SELECT id FROM source_revisions
                WHERE source_id = :source_id AND locator = :locator AND revision = :revision
            """),
            key,
        ).scalar_one()
        return identifier

    # ---- identities ----

    def _link_teams(self) -> dict[TeamKey, int]:
        stored = {
            (row.country_code, row.name): row.id
            for row in self.connection.execute(text("SELECT id, country_code, name FROM teams"))
        }
        if missing := set(stored) ^ set(self.review.teams):
            raise IngestionError(f"The review list and the teams differ: {', '.join(sorted(n for _c, n in missing))}")
        for key, item in self.review.teams.items():
            self._revision(self.snapshot.item(item))
            self._count(
                "team_external_ids", add_external_id(self.connection, SOURCE, item, stored[key], LinkMethod.REVIEWED)
            )
        return stored

    def _save_identities(self, kind: LiteralString, items: Sequence[str]) -> dict[str, int]:
        """Our id for each item. The item decides, never the name."""
        found = {
            row.external_id: row.id
            for row in self.connection.execute(
                text(f"SELECT external_id, {kind}_id AS id FROM {kind}_external_ids WHERE source_id = :source_id"),  # noqa: S608
                {"source_id": self.source_id},
            )
        }
        for identifier in items:
            item = self.snapshot.item(identifier)
            if item.label == identifier:
                raise IngestionError(f"Wikidata has no English name for {identifier}")
            if identifier not in found:
                found[identifier] = self.connection.execute(
                    text(f"INSERT INTO {kind}s (name) VALUES (:name) RETURNING id"),  # noqa: S608
                    {"name": item.label},
                ).scalar_one()
                self._count(f"{kind}s", True)
                row = {"source_id": self.source_id, "external_id": identifier, f"{kind}_id": found[identifier]}
                insert_rows(self.connection, self.result, f"{kind}_external_ids", [row])
            else:
                self.result.unchanged += 1
        return {identifier: found[identifier] for identifier in items}

    def _count(self, table: str, inserted: bool) -> None:
        if inserted:
            self.result.inserted += 1
            self.result.inserted_by_table[table] += 1
        else:
            self.result.unchanged += 1

    # ---- managers ----

    def _save_appointments(self, team_of: Mapping[str, int]) -> dict[str, int]:
        left_out: Counter[str] = Counter()
        spells = []
        for statements in _by_pair(coaching_statements(self.snapshot, sorted(team_of))):
            dated = [s for s in statements if s.period.start is not None or s.period.end is not None]
            left_out["without any date"] += len(statements) - len(dated)
            for spell in group([s for s in dated if s.period.overlaps(FIRST_DAY, LAST_DAY)]):
                used = [s for s in spell if s.id not in self.review.refused]
                left_out["refused by the review"] += len(spell) - len(used)
                if not used:
                    continue
                if any(s.stated_by == "team" or s.id in self.review.accepted for s in used):
                    spells.append(used)
                else:
                    left_out["only on the coach's page and not reviewed"] += len(used)
        managers = self._save_identities("manager", sorted({s.subject for spell in spells for s in spell}))
        rows = [
            self._spell(
                spell, team_of, managers, lambda s: {"role": s.role, "start_basis": "not_stated", "announced_on": None}
            )
            for spell in spells
        ]
        self._record(APPOINTMENTS, rows)
        self.result.changes += [f"statements left out: {count} {reason}" for reason, count in left_out.items() if count]
        return managers

    def _spell(self, spell: Sequence[Statement], team_of: Any, subjects: Any, own: Any) -> list[SpellStatement]:
        reviewed = [s for s in spell if s.id in self.review.accepted]
        chosen = reviewed[0] if reviewed else preferred(spell)
        return [
            SpellStatement(
                statement=statement,
                team_id=team_of[statement.team],
                subject_id=subjects[statement.subject],
                source_id=self.source_id,
                source_revision_id=self._revision(
                    self.snapshot.item(statement.team if statement.stated_by == "team" else statement.subject)
                ),
                own=own(statement),
                accepted=statement is chosen,
                note=self.review.accepted.get(statement.id),
            )
            for statement in spell
        ]

    def _record(self, table: Any, spells: Sequence[Sequence[SpellStatement]]) -> None:
        record_spells(
            self.connection, self.result, table, spells,
            observed_at=self.snapshot.retrieved_at,
            observed_before=self.observed_before,
            withdrawn=self.review.refused,
        )  # fmt: skip

    # ---- grounds ----

    def _stated_grounds(self) -> dict[str, int]:
        """The grounds of the finals whose item names one, not only a city: ground -> first year of the season."""
        return {
            ground: self.review.finals[item] for item, ground in self.review.final_grounds.items() if ground is not None
        }

    def _save_venue(self, item: Item, venue_id: int) -> None:
        source = {"source_id": self.source_id, "source_revision_id": self._revision(item)}
        stored = self.connection.execute(
            text("SELECT 1 FROM venue_details WHERE venue_id = :venue_id AND source_revision_id = :source_revision_id"),
            source | {"venue_id": venue_id},
        ).first()
        position = next(iter(values(item, COORDINATES)), None)
        opened = [
            (found, claim["evidence"])
            for claim in values(item, OPENED)
            if (found := date_range(claim["value"])) is not None
        ]
        first, first_evidence = min(opened, key=lambda found: found[0].earliest, default=(None, None))
        evidence = {
            "position_evidence": None if position is None else position["evidence"],
            "opened_evidence": first_evidence,
        }
        details = {
            "venue_id": venue_id,
            "latitude": None if position is None else position["value"]["latitude"],
            "longitude": None if position is None else position["value"]["longitude"],
            "opened_earliest": None if first is None else first.earliest,
            "opened_latest": None if first is None else first.latest,
        }
        if stored is None:
            insert_rows(self.connection, self.result, "venue_details", [details | evidence | source])
        else:
            self.result.unchanged += 1
            for column, value in evidence.items():
                self._complete("venue_details", column, value, source | {"venue_id": venue_id})
        undated = Period(None, None, "not_stated")
        stated_names = [("label", "en", item.label, undated, "none")]  # labels and aliases have no references
        stated_names += [("alias", "en", name, undated, "none") for name in item.aliases]
        for claim in values(item, OFFICIAL_NAME):
            name = claim["value"]
            stated_names.append(("official", name["language"], name["text"].strip(), period(claim), claim["evidence"]))
        self._add_dated(
            "venue_names", venue_id, source,
            [
                ({"kind": kind, "language": language, "name": name}, stated.start, stated.end, origin)
                for kind, language, name, stated, origin in stated_names
            ],
        )  # fmt: skip
        capacities = []
        for claim in values(item, CAPACITY):
            if claim["id"] in self.review.refused:
                continue
            stated = period(claim)
            row = {
                "capacity": round(claim["value"]),
                "statement_id": claim["id"],
                "preferred": claim["rank"] == "preferred",
            }
            if row["capacity"] > 0:
                capacities.append((row, stated.start or _point_in_time(claim), stated.end, claim["evidence"]))
        self._add_dated("venue_capacities", venue_id, source, capacities)

    def _add_dated(
        self,
        table: LiteralString,
        venue_id: int,
        source: Mapping[str, int],
        rows: Sequence[tuple[dict[str, Any], DateRange | None, DateRange | None, str]],
    ) -> None:
        """Adds what the item did not say before. What a later snapshot adds about earlier days was not known then."""
        stored = [
            dict(row)
            for row in self.connection.execute(
                text(f"SELECT * FROM {table} WHERE venue_id = :venue_id"),  # noqa: S608 - module constants
                {"venue_id": venue_id},
            ).mappings()
        ]
        new = []
        for own, start, end, evidence in rows:
            row = own | dates(start, end)
            same = next((old for old in stored if all(old[name] == value for name, value in row.items())), None)
            if same is not None:
                self.result.unchanged += 1
                self._complete(table, "evidence", evidence, {"id": same["id"]})
                continue
            new.append(
                {
                    "venue_id": venue_id,
                    **row,
                    "evidence": evidence,
                    **self._first_known(start, first=not stored),
                    **source,
                }
            )
        insert_rows(self.connection, self.result, table, new)

    def _complete(self, table: LiteralString, column: LiteralString, value: str | None, key: Mapping[str, int]) -> None:
        """Adds the origin to a row that was imported before origins were kept (revision 0007). One that is
        recorded stays."""
        where = " AND ".join(f"{name} = :{name}" for name in key)
        done = self.connection.execute(
            text(f"UPDATE {table} SET {column} = :value WHERE {column} IS NULL AND {where}"),  # noqa: S608
            {**key, "value": value},
        )
        if value is not None:
            self.result.updated += done.rowcount

    def _first_known(self, start: DateRange | None, *, first: bool) -> dict[str, Any]:
        if start is None:
            return {"availability": Availability.UNKNOWN.value, "available_at": None, "availability_basis": "no date"}
        known = end_of(start.latest)
        if first or (self.observed_before is not None and known > self.observed_before):
            basis, status = "end of the stated day", Availability.RECONSTRUCTED
        else:
            basis, status, known = "seen in this snapshot", Availability.VERIFIED, self.snapshot.retrieved_at
        return {"availability": status.value, "available_at": known, "availability_basis": basis}

    def _save_team_venues(
        self, teams: Mapping[TeamKey, int], team_of: Mapping[str, int], venues: Mapping[str, int]
    ) -> None:
        key_of = {item: key for key, item in self.review.teams.items()}
        spells = []
        found = set()
        for statements in _by_pair(ground_statements(self.snapshot, sorted(team_of))):
            key = key_of[statements[0].team]
            if statements[0].subject not in self.review.team_grounds[key]:
                continue
            found.add((key, statements[0].subject))
            spells += group([s for s in statements if s.id not in self.review.refused])
        wanted = {(key, ground) for key, grounds in self.review.team_grounds.items() for ground in grounds}
        if missing := wanted - found:
            teams_without = ", ".join(sorted(key[1] for key, _ground in missing))
            raise IngestionError(f"No statement links these teams with their ground: {teams_without}")

        def use(statement: Statement) -> dict[str, str]:
            temporary = (key_of[statement.team], statement.subject) in self.review.temporary
            return {"use": "temporary" if temporary else "home"}

        self._record(TEAM_VENUES, [self._spell(spell, team_of, venues, use) for spell in spells])

    def _save_checks(self, teams: Mapping[TeamKey, int], venues: Mapping[str, int]) -> None:
        key_of = {team_id: key for key, team_id in teams.items()}
        rows = self.connection.execute(
            text("""
                SELECT s.id, c.key AS competition, s.start_year, s.starts_on, t.team_id
                FROM season_teams t JOIN seasons s ON s.id = t.season_id JOIN competitions c ON c.id = s.competition_id
                ORDER BY s.id, t.team_id
            """)
        ).all()
        for row in rows:
            season = (row.competition, row.start_year)
            check = self.review.ground_check(season, key_of[row.team_id])
            save_row(
                self.connection, self.result, "home_ground_checks", {"season_id": row.id, "team_id": row.team_id},
                {
                    "result": check.result,
                    "venue_id": None if check.ground is None else venues[check.ground],
                    "note": check.note,
                    "reference_url": self.review.articles[season][0],
                    "checked_on": self.review.checked_on,
                    "availability": Availability.RECONSTRUCTED.value,
                    "available_at": datetime.combine(row.starts_on, time(), tzinfo=UTC),
                    "availability_basis": "first day of the season",
                },
            )  # fmt: skip

    # ---- single matches ----

    def _save_finals(self, venues: Mapping[str, int]) -> None:
        for item, start_year in self.review.finals.items():
            match, ground = self.snapshot.item(item), self.review.final_grounds[item]
            row = self.connection.execute(
                text("""
                    SELECT f.id, f.season_id, s.kickoff_date FROM fixtures f
                    JOIN stages st ON st.id = f.stage_id AND st.key = 'final'
                    JOIN seasons se ON se.id = f.season_id AND se.start_year = :start_year
                    JOIN competitions c ON c.id = se.competition_id AND c.key = 'champions-league'
                    JOIN LATERAL (SELECT * FROM fixture_schedules x WHERE x.fixture_id = f.id AND x.accepted
                                  ORDER BY x.id DESC LIMIT 1) s ON TRUE
                """),
                {"start_year": start_year},
            ).one()
            days = [found for claim in values(match, POINT_IN_TIME) if (found := date_range(claim["value"]))]
            if days != [DateRange(row.kickoff_date, row.kickoff_date)]:
                raise IngestionError(f"{item} is not the final of {start_year}: the days differ")
            places = [claim["value"] for claim in values(match, LOCATION)]
            if ground is None:
                if any(True for place in places for _claim in values(self.snapshot.item(place), CAPACITY)):
                    raise IngestionError(f"{item} names a ground, but the review list says it does not")
                self._note_unknown(
                    row.id, row.season_id, "A neutral ground: the source names only the city", self._revision(match)
                )
                continue
            stated = next((claim for claim in values(match, LOCATION) if claim["value"] == ground), None)
            if stated is None:
                raise IngestionError(f"{item} does not name the ground {ground}")
            save_row(
                self.connection, self.result, "fixture_venues", {"fixture_id": row.id},
                {
                    "venue_id": venues[ground],
                    "neutral": True,
                    "evidence": stated["evidence"],
                    "availability": Availability.RECONSTRUCTED.value,
                    "available_at": datetime.combine(row.kickoff_date, time(), tzinfo=UTC),
                    "availability_basis": "start of the match day",
                    "source_id": self.source_id,
                    "source_revision_id": self._revision(match),
                },
            )  # fmt: skip

    def _note_moved_matches(self, teams: Mapping[TeamKey, int]) -> None:
        for moved in self.review.moved_matches:
            rows = self.connection.execute(
                text("""
                    SELECT f.id, f.season_id FROM fixtures f JOIN seasons s ON s.id = f.season_id
                    JOIN competitions c ON c.id = s.competition_id
                    WHERE c.key = :competition AND s.start_year = :start_year
                      AND f.home_team_id = :home AND f.away_team_id = :away
                """),
                {
                    "competition": moved.season[0],
                    "start_year": moved.season[1],
                    "home": teams[moved.home],
                    "away": teams[moved.away],
                },
            ).all()
            if len(rows) != 1:
                raise IngestionError(f"{moved.home[1]} v {moved.away[1]} is not one match of {moved.season}")
            self._note_unknown(rows[0].id, rows[0].season_id, moved.note, self.revisions[SNAPSHOT])

    def _note_unknown(self, fixture_id: int, season_id: int, detail: str, revision: int) -> None:
        exists = self.connection.execute(
            text("SELECT 1 FROM data_issues WHERE fixture_id = :id AND kind = 'venue_unknown'"), {"id": fixture_id}
        ).first()
        if exists is not None:
            self.result.unchanged += 1
            return
        issue = {
            "season_id": season_id,
            "fixture_id": fixture_id,
            "source_revision_id": revision,
            "kind": "venue_unknown",
            "detail": detail,
        }
        insert_rows(self.connection, self.result, "data_issues", [issue])


def _by_pair(statements: Sequence[Statement]) -> list[list[Statement]]:
    pairs: defaultdict[tuple[str, str], list[Statement]] = defaultdict(list)
    for statement in statements:
        pairs[statement.team, statement.subject].append(statement)
    return [pairs[key] for key in sorted(pairs)]


def _point_in_time(claim: Mapping[str, Any]) -> DateRange | None:
    stated = claim["qualifiers"].get(POINT_IN_TIME, [])
    return date_range(stated[0]) if len(stated) == 1 and stated[0] is not None else None


# ---- the command ----


def main(
    arguments: Sequence[str] | None = None, *, settings: Settings | None = None, stdout: TextIO = sys.stdout
) -> int:
    parser = argparse.ArgumentParser(description="Imports managers and grounds from a Wikidata snapshot.")
    parser.add_argument("--snapshot", type=Path, required=True, help="the file written by fetch_wikidata")
    parser.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    options = parser.parse_args(arguments)
    review = read_review()
    try:
        snapshot = load_snapshot(options.snapshot, review.snapshot_sha256)
    except (IngestionError, OSError) as error:
        print(f"failed, nothing changed: {error}", file=stdout)
        return 1
    return run_command(
        lambda database: import_wikidata(database, snapshot, review, apply=options.apply),
        apply=options.apply,
        settings=settings,
        stdout=stdout,
    )


if __name__ == "__main__":
    sys.exit(main())
