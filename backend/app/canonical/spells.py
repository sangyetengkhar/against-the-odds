"""Spells: a manager at a team, or a team at a ground. How they are stored, and what was known when.

A spell can be stated twice, on the team's page and on the other page. One statement is accepted and
counts; the other is kept beside it. Which one: the more precise dates win, then a reference, then the
team's page. Different dates are not averaged or merged.

When it was known (reconstructed): a dated start or end at the end of the last day it can mean, in UTC.
A month or a year therefore becomes known late, never early. An undated statement has no time and is
never returned for a past moment.

A later snapshot adds versions and never changes one:
- An end that is new and falls after the snapshot before is news: known from its own day.
- Any other change to a statement is a correction, known only from when we saw it. So is a statement that is
  new although its spell began earlier.
- A statement that disappeared stops the import until a person lists it in the review. Then it no longer
  counts, from when we saw that.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final, LiteralString

from sqlalchemy import Connection, text

from app.canonical.availability import Availability, QueryMode, as_of_parameters
from app.canonical.fixtures import insert_rows
from app.canonical.ingestion import ImportResult, IngestionError
from app.canonical.wikidata import DateRange, Period, Statement

# Two statements describe the same spell if they could start within this many days of each other: pages differ
# between the announcement, the start of the contract and the first match.
SAME_SPELL_WITHIN: Final = timedelta(days=62)
_SEEN: Final = "seen in this snapshot"


@dataclass(frozen=True)
class SpellTable:
    spells: LiteralString
    versions: LiteralString
    spell_id: LiteralString
    subject_id: LiteralString
    own_columns: tuple[LiteralString, ...]


APPOINTMENTS: Final = SpellTable(
    "appointments", "appointment_versions", "appointment_id", "manager_id", ("role", "start_basis", "announced_on")
)
TEAM_VENUES: Final = SpellTable("team_venues", "team_venue_versions", "team_venue_id", "venue_id", ("use",))
_PERIOD_COLUMNS: Final[tuple[LiteralString, ...]] = (
    "start_earliest", "start_latest", "end_earliest", "end_latest", "end_state",
)  # fmt: skip


@dataclass(frozen=True)
class SpellStatement:
    """A statement with our own ids and what the table stores besides its dates."""

    statement: Statement
    team_id: int
    subject_id: int
    source_id: int
    source_revision_id: int
    own: Mapping[str, Any]
    accepted: bool = False
    note: str | None = None


def end_of(day: date) -> datetime:
    return datetime.combine(day + timedelta(days=1), time(), tzinfo=UTC)


# ---- which statements belong together, and which one counts ----


def same_spell(one: Period, other: Period) -> bool:
    if one.start is not None and other.start is not None:
        return (
            one.start.earliest - SAME_SPELL_WITHIN <= other.start.latest
            and other.start.earliest - SAME_SPELL_WITHIN <= one.start.latest
        )
    if one.end is not None and other.end is not None:
        return one.end.earliest <= other.end.latest and other.end.earliest <= one.end.latest
    return (one.start is None and one.end is None) or (other.start is None and other.end is None)


def group(statements: Sequence[Statement]) -> list[list[Statement]]:
    """The statements about one team and one subject, spell by spell. The team's page makes the spells;
    a statement of the other page joins the first one it fits or is a spell of its own."""
    spells: list[list[Statement]] = []
    for statement in sorted(statements, key=lambda s: (s.stated_by != "team", _first_day(s.period), s.id)):
        fitting = [
            spell
            for spell in spells
            if same_spell(spell[0].period, statement.period)
            and all(member.stated_by != statement.stated_by for member in spell)
        ]
        if fitting:
            fitting[0].append(statement)
        else:
            spells.append([statement])
    return spells


def preferred(statements: Sequence[Statement]) -> Statement:
    def rank(statement: Statement) -> tuple[int, int, int, int, str]:
        period = statement.period
        width = sum((bound.latest - bound.earliest).days for bound in (period.start, period.end) if bound is not None)
        missing = (period.start is None) + (period.end is None)
        return missing, width, statement.evidence != "referenced", statement.stated_by != "team", statement.id

    return min(statements, key=rank)


def _first_day(period: Period) -> date:
    return date.min if period.start is None else period.start.earliest


# ---- storing ----


def record_spells(
    connection: Connection,
    result: ImportResult,
    table: SpellTable,
    spells: Sequence[Sequence[SpellStatement]],
    *,
    observed_at: datetime,
    observed_before: datetime | None,
    withdrawn: Mapping[str, str],
) -> None:
    """Stores what a snapshot says. `observed_before` is the time of the snapshot before it, if any;
    `withdrawn` are the statements a person confirmed as gone (statement -> reason)."""
    newest = _newest_versions(connection, table)
    versions = []
    seen = set()
    for spell in spells:
        known = {newest[s.statement.id][table.spell_id] for s in spell if s.statement.id in newest}
        if len(known) > 1:
            raise IngestionError(f"Statements of different {table.spells} now belong together: {spell[0].statement.id}")
        spell_id = known.pop() if known else None
        if spell_id is None:
            spell_id = connection.execute(
                text(
                    f"INSERT INTO {table.spells} (team_id, {table.subject_id}) "  # noqa: S608 - module constants
                    "VALUES (:team_id, :subject_id) RETURNING id"
                ),
                {"team_id": spell[0].team_id, "subject_id": spell[0].subject_id},
            ).scalar_one()
            result.inserted += 1
            result.inserted_by_table[table.spells] += 1
        for stated in spell:
            seen.add(stated.statement.id)
            row = _row(stated)
            before = newest.get(stated.statement.id)
            if before is not None and all(
                before[name] == row[name] for name in (*_PERIOD_COLUMNS, *stated.own, "accepted")
            ):
                result.unchanged += 1
                continue
            row |= _availability(stated.statement.period, row, before, observed_at, observed_before)
            versions.append({table.spell_id: spell_id, **row})
            if before is not None:
                result.changes.append(f"{table.spells} {spell_id}: statement {stated.statement.id} changed")
    versions += _withdraw(connection, table, newest, seen, observed_at, withdrawn, result)
    insert_rows(connection, result, table.versions, versions)


def _newest_versions(connection: Connection, table: SpellTable) -> dict[str, dict[str, Any]]:
    rows = connection.execute(
        text(f"SELECT DISTINCT ON (statement_id) * FROM {table.versions} ORDER BY statement_id, id DESC")  # noqa: S608
    )
    return {row["statement_id"]: dict(row) for row in rows.mappings()}


def _row(stated: SpellStatement) -> dict[str, Any]:
    statement = stated.statement
    return {
        **dates(statement.period.start, statement.period.end),
        "end_state": statement.period.end_state,
        **stated.own,
        "statement_id": statement.id,
        "stated_by": statement.stated_by,
        "accepted": stated.accepted,
        "note": stated.note,
        "evidence": statement.evidence,
        "reference_url": statement.reference_url,
        "source_id": stated.source_id,
        "source_revision_id": stated.source_revision_id,
    }


def dates(start: DateRange | None, end: DateRange | None) -> dict[str, date | None]:
    return {
        "start_earliest": None if start is None else start.earliest,
        "start_latest": None if start is None else start.latest,
        "end_earliest": None if end is None else end.earliest,
        "end_latest": None if end is None else end.latest,
    }


def _availability(
    period: Period,
    row: Mapping[str, Any],
    before: Mapping[str, Any] | None,
    observed_at: datetime,
    observed_before: datetime | None,
) -> dict[str, Any]:
    end_known = None if period.end is None else end_of(period.end.latest)
    if period.start is None:
        return {
            "availability": Availability.UNKNOWN.value,
            "available_at": None,
            "availability_basis": "no start date",
            "end_available_at": end_known,
        }
    start_known = end_of(period.start.latest)
    changed = set()
    if before is not None:
        changed = {name for name in row if name in before and name not in _PROVENANCE and row[name] != before[name]}
    ended = (
        changed <= {"end_earliest", "end_latest", "end_state"} and before is not None and before["end_latest"] is None
    )
    is_news = observed_before is None or (
        (end_known is not None and end_known > observed_before) if ended else start_known > observed_before
    )
    if is_news and (before is None or ended):
        return {
            "availability": Availability.RECONSTRUCTED.value if before is None else before["availability"],
            "available_at": start_known if before is None else before["available_at"],
            "availability_basis": "end of the stated day" if before is None else before["availability_basis"],
            "end_available_at": end_known,
        }
    return {
        "availability": Availability.VERIFIED.value,
        "available_at": max(observed_at, start_known),
        "availability_basis": _SEEN,
        "end_available_at": None if end_known is None else max(observed_at, end_known),
    }


# A change of these alone is not a change of what is said.
_PROVENANCE: Final = frozenset({"source_id", "source_revision_id", "evidence", "reference_url", "note"})


def _withdraw(
    connection: Connection,
    table: SpellTable,
    newest: Mapping[str, Mapping[str, Any]],
    seen: set[str],
    observed_at: datetime,
    withdrawn: Mapping[str, str],
    result: ImportResult,
) -> list[dict[str, Any]]:
    gone = sorted(set(newest) - seen)
    if undecided := [statement for statement in gone if newest[statement]["accepted"] and statement not in withdrawn]:
        raise IngestionError(f"{table.spells}: statements that are gone need a decision: {', '.join(undecided)}")
    rows = []
    for statement in gone:
        row = dict(newest[statement])
        if not row["accepted"]:
            result.unchanged += 1
            continue
        if row["availability"] == Availability.UNKNOWN:
            row["available_at"] = None
        else:
            row |= {"availability": Availability.VERIFIED.value, "available_at": observed_at}
        for name in ("id", "recorded_at"):
            del row[name]
        # The revision that last had the statement stays its source: UNIQUE (statement, revision) allows one
        # row per revision, so the withdrawal names the snapshot's own revision.
        row |= {"accepted": False, "note": withdrawn[statement], "availability_basis": _SEEN}
        row["source_revision_id"] = _snapshot_revision(connection)
        rows.append(row)
        result.changes.append(f"{table.spells} {row[table.spell_id]}: statement {statement} withdrawn")
    return rows


def _snapshot_revision(connection: Connection) -> int:
    newest: int = connection.execute(
        text("SELECT max(id) FROM source_revisions WHERE locator = 'snapshot'")
    ).scalar_one()
    return newest


# ---- reading ----


@dataclass(frozen=True)
class Spell:
    """A spell as it was known at a moment. `end` is set only if the end was known by then."""

    id: int
    team_id: int
    subject_id: int
    name: str
    start: DateRange
    end: DateRange | None
    end_state: str
    stated_by: str
    evidence: str  # referenced, wikipedia (the only origin the source names) or none
    own: Mapping[str, Any]

    def may_cover(self, day: date) -> bool:
        return self.start.earliest <= day and (self.end is None or self.end.latest >= day)

    def covers(self, day: date) -> bool:
        """For certain, as far as the statement goes. Without an end, only the team's own page is taken as saying
        that the spell went on: many coaches' pages were never closed."""
        if self.start.latest > day:
            return False
        if self.end is not None:
            return self.end.earliest >= day
        return self.end_state == "dated" or (self.end_state == "not_stated" and self.stated_by == "team")


@dataclass(frozen=True)
class _Version:
    spell: Spell
    statement_id: str
    accepted: bool
    availability: Availability
    available_at: datetime
    end_available_at: datetime | None


class SpellHistory:
    """Every version for some teams, read once and asked about any number of moments."""

    def __init__(self, versions: Sequence[_Version]) -> None:
        self._versions: dict[int, list[_Version]] = {}
        for version in versions:
            self._versions.setdefault(version.spell.team_id, []).append(version)

    def as_of(self, team_id: int, moment: datetime, mode: QueryMode) -> list[Spell]:
        """The team's accepted spells as known at the moment, each end only if it was known too."""
        parameters = as_of_parameters(moment, mode)
        newest: dict[str, _Version] = {}
        for version in self._versions.get(team_id, []):  # oldest first
            if version.availability.value in parameters["accepted"] and version.available_at <= moment:
                newest[version.statement_id] = version
        return [_as_known(version, moment) for version in newest.values() if version.accepted]


def _as_known(version: _Version, moment: datetime) -> Spell:
    if version.end_available_at is None or version.end_available_at <= moment:
        return version.spell
    return replace(version.spell, end=None)


def read_history(connection: Connection, table: SpellTable, team_ids: Sequence[int]) -> SpellHistory:
    names: LiteralString = "managers" if table is APPOINTMENTS else "venues"
    rows = connection.execute(
        text(f"""
            SELECT fact.*, s.team_id, s.{table.subject_id} AS subject_id, n.name AS subject_name
            FROM {table.versions} fact
            JOIN {table.spells} s ON s.id = fact.{table.spell_id}
            JOIN {names} n ON n.id = s.{table.subject_id}
            WHERE s.team_id = ANY(:teams) AND fact.available_at IS NOT NULL
            ORDER BY fact.id
        """),  # noqa: S608 - module constants
        {"teams": list(team_ids)},
    )
    return SpellHistory([_version(dict(row), table) for row in rows.mappings()])


def _version(row: Mapping[str, Any], table: SpellTable) -> _Version:
    end = None if row["end_earliest"] is None else DateRange(row["end_earliest"], row["end_latest"])
    spell = Spell(
        id=row[table.spell_id],
        team_id=row["team_id"],
        subject_id=row["subject_id"],
        name=row["subject_name"],
        start=DateRange(row["start_earliest"], row["start_latest"]),
        end=end,
        end_state=row["end_state"],
        stated_by=row["stated_by"],
        evidence=row["evidence"],
        own={name: row[name] for name in table.own_columns},
    )
    return _Version(
        spell, row["statement_id"], row["accepted"], Availability(row["availability"]), row["available_at"],
        row["end_available_at"],
    )  # fmt: skip
