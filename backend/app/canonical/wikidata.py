"""Reads a Wikidata snapshot: who coached a club when, and which grounds it used.

A snapshot is one JSON file with the few properties we use of each item, written by
fetch_wikidata. Reading it involves no network and no database.

A date keeps the precision it was stated with: a month or a year becomes the range of days it can
mean, never a chosen day. Wikidata's start and end times do not say what they mean (announcement,
start of the contract, first working day), so nothing here claims to know.
"""

import calendar
import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, Final

from app.canonical.ingestion import IngestionError

SOURCE: Final = "wikidata"

HEAD_COACH: Final = "P286"  # on a club
COACH_OF: Final = "P6087"  # on a person
HOME_VENUE: Final = "P115"  # on a club
OCCUPANT: Final = "P466"  # on a ground
LOCATION: Final = "P276"  # on a match
COORDINATES: Final = "P625"
CAPACITY: Final = "P1083"
OFFICIAL_NAME: Final = "P1448"
OPENED: Final = "P1619"
START: Final = "P580"
END: Final = "P582"
POINT_IN_TIME: Final = "P585"
ROLES: Final = ("P3831", "P2868", "P39", "P5102")
STATED_IN: Final = "P248"
REFERENCE_URL: Final = "P854"

# What a role qualifier says. Anything else leaves the role "not_stated": most statements do not
# call a coach permanent, so neither do we.
_ROLE: Final = {"Q1050607": "caretaker", "Q4895105": "interim", "Q1413682": "interim"}
# Assistant coach, goalkeeping coach, football executive: not in charge of the team.
_NOT_IN_CHARGE: Final = frozenset({"Q11703711", "Q2445218", "Q123197930"})

_DAY, _MONTH, _YEAR = 11, 10, 9


@dataclass(frozen=True)
class DateRange:
    """The first and the last day a stated date can mean."""

    earliest: date
    latest: date


@dataclass(frozen=True)
class Period:
    start: DateRange | None
    end: DateRange | None
    end_state: str  # dated, not_stated (no end is given) or unknown (the source says it is unknown)

    def overlaps(self, first: date, last: date) -> bool:
        """Whether any part may fall within the days given. An unknown bound does not exclude."""
        return (self.start is None or self.start.earliest <= last) and (self.end is None or self.end.latest >= first)


@dataclass(frozen=True)
class Statement:
    """One statement that links a club with a coach or a ground."""

    id: str
    team: str
    subject: str  # the person or the ground
    stated_by: str  # the item that carries it: team, person or venue
    role: str
    period: Period
    evidence: str  # referenced, wikipedia (only "imported from") or none
    reference_url: str | None


@dataclass(frozen=True)
class Item:
    id: str
    revision: int
    modified: datetime
    label: str
    aliases: tuple[str, ...]
    claims: Mapping[str, Sequence[Mapping[str, Any]]]
    sha256: str  # of the item as the snapshot has it


@dataclass(frozen=True)
class Snapshot:
    retrieved_at: datetime
    items: Mapping[str, Item]

    def item(self, identifier: str) -> Item:
        try:
            return self.items[identifier]
        except KeyError:
            raise IngestionError(f"The Wikidata snapshot has no item {identifier}") from None


def read_snapshot(content: bytes) -> Snapshot:
    document = json.loads(content)
    items = {}
    for identifier, item in document["items"].items():
        if not item["label"]:
            raise IngestionError(f"Wikidata's {identifier} has no English name")
        items[identifier] = Item(
            id=identifier,
            revision=item["revision"],
            modified=datetime.fromisoformat(item["modified"]),
            label=item["label"],
            aliases=tuple(item["aliases"]),
            claims=item["claims"],
            sha256=sha256(json.dumps(item, sort_keys=True).encode()).hexdigest(),
        )
    return Snapshot(datetime.fromisoformat(document["retrievedAt"]), items)


def load_snapshot(path: Path, expected_sha256: str) -> Snapshot:
    content = path.read_bytes()
    if sha256(content).hexdigest() != expected_sha256:
        raise IngestionError(f"{path.name} does not have the checksum of the manifest")
    return read_snapshot(content)


# ---- values ----


def date_range(value: Mapping[str, Any]) -> DateRange | None:
    """None when the date is less precise than a year or before the common era."""
    written, precision = value["time"], value["precision"]
    if written.startswith("-") or precision < _YEAR:
        return None
    year, month, day = int(written[1:5]), int(written[6:8]), int(written[9:11])
    if precision >= _DAY:
        exact = date(year, month, day)
        return DateRange(exact, exact)
    if precision == _MONTH:
        return DateRange(date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1]))
    return DateRange(date(year, 1, 1), date(year, 12, 31))


def _bound(claim: Mapping[str, Any], name: str) -> tuple[DateRange | None, str]:
    """A qualifier's date and whether it is dated, not_stated or unknown. Several dates of one
    qualifier contradict each other: the range covers them all."""
    values = claim["qualifiers"].get(name, [])
    if not values:
        return None, "not_stated"
    ranges = [date_range(value) for value in values if isinstance(value, Mapping) and "time" in value]
    known = [found for found in ranges if found is not None]
    if len(known) != len(values):
        return None, "unknown"
    return DateRange(min(r.earliest for r in known), max(r.latest for r in known)), "dated"


def period(claim: Mapping[str, Any]) -> Period:
    start, _state = _bound(claim, START)
    end, end_state = _bound(claim, END)
    if start is not None and end is not None and start.earliest > end.latest:
        return Period(None, None, "unknown")  # it contradicts itself, so it says nothing
    return Period(start, end, end_state)


def values(item: Item, name: str) -> Iterator[Mapping[str, Any]]:
    """The item's statements of one property that have a value, without the deprecated ones."""
    for claim in item.claims.get(name, []):
        if claim["rank"] != "deprecated" and claim["value"] is not None:
            yield claim


# ---- statements about a club ----


def coaching_statements(snapshot: Snapshot, teams: Sequence[str]) -> list[Statement]:
    """Head coaches as the club's item and the coach's own item state them, assistants left out."""
    return _statements(snapshot, teams, HEAD_COACH, COACH_OF, "person")


def ground_statements(snapshot: Snapshot, teams: Sequence[str]) -> list[Statement]:
    return _statements(snapshot, teams, HOME_VENUE, OCCUPANT, "venue")


def _statements(
    snapshot: Snapshot, teams: Sequence[str], from_team: str, from_subject: str, subject_kind: str
) -> list[Statement]:
    found = [
        _statement(claim, team, claim["value"], "team")
        for team in teams
        for claim in values(snapshot.item(team), from_team)
        if claim["value"] in snapshot.items
    ]
    ours = set(teams)
    found += [
        _statement(claim, claim["value"], item.id, subject_kind)
        for item in snapshot.items.values()
        for claim in values(item, from_subject)
        if claim["value"] in ours
    ]
    return [statement for statement in found if statement is not None]


def _statement(claim: Mapping[str, Any], team: str, subject: str, stated_by: str) -> Statement | None:
    roles = {value for name in ROLES for value in claim["qualifiers"].get(name, []) if isinstance(value, str)}
    if roles & _NOT_IN_CHARGE:
        return None
    stated = sorted({_ROLE[role] for role in roles if role in _ROLE})
    return Statement(
        id=claim["id"],
        team=team,
        subject=subject,
        stated_by=stated_by,
        role=stated[0] if stated else "not_stated",
        period=period(claim),
        evidence=claim["evidence"],
        reference_url=claim["url"],
    )
