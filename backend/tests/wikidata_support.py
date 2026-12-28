"""Small made-up Wikidata snapshots and review lists for the tests."""

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Any

from app.canonical.wikidata import (
    CAPACITY,
    COACH_OF,
    COORDINATES,
    HEAD_COACH,
    HOME_VENUE,
    OPENED,
    Snapshot,
    read_snapshot,
)
from app.canonical.wikidata_review import Review, parse_review

ARSENAL, CHELSEA, EVERTON = "Q1", "Q2", "Q3"
CLUBS = {ARSENAL: "Arsenal FC", CHELSEA: "Chelsea FC", EVERTON: "Everton FC"}
GROUNDS = {"Q11": "Emirates Stadium", "Q12": "Stamford Bridge", "Q13": "Goodison Park", "Q14": "New Ground"}
FIRST_SNAPSHOT = datetime(2026, 12, 27, tzinfo=UTC)
CARETAKER, INTERIM, ASSISTANT = "Q1050607", "Q4895105", "Q11703711"


def when(value: str) -> dict[str, Any]:
    """2024, 2024-07 or 2024-07-01, as Wikidata writes it."""
    parts = value.split("-")
    return {"time": "+" + "-".join([*parts, "00", "00"][:3]) + "T00:00:00Z", "precision": 8 + len(parts)}


def claim(identifier: str, value: Any, start: str | None = None, end: str | None = None, **more: Any) -> dict[str, Any]:
    qualifiers: dict[str, Any] = {}
    if start is not None:
        qualifiers["P580"] = [when(start)]
    if end is not None:
        qualifiers["P582"] = [None if end == "unknown" else when(end)]
    if "role" in more:
        qualifiers["P3831"] = [more["role"]]
    if "on" in more:
        qualifiers["P585"] = [when(more["on"])]
    return {
        "id": identifier,
        "rank": more.get("rank", "normal"),
        "value": value,
        "qualifiers": qualifiers,
        "evidence": more.get("evidence", "referenced"),
        "url": None,
    }


def item(label: str, claims: Mapping[str, Sequence[Mapping[str, Any]]], revision: int = 1) -> dict[str, Any]:
    return {
        "revision": revision,
        "modified": "2026-12-01T00:00:00+00:00",
        "label": label,
        "aliases": [],
        "claims": claims,
    }


def snapshot(
    coaches: Mapping[str, Sequence[Mapping[str, Any]]],
    people: Mapping[str, Any] | None = None,
    *,
    at: datetime = FIRST_SNAPSHOT,
    revision: int = 1,
    items: Mapping[str, Any] | None = None,
) -> Snapshot:
    """The three clubs with the coaches given (club -> statements), and the people's own pages."""
    grounds = dict(zip(CLUBS, GROUNDS, strict=False))
    document = {
        "retrievedAt": at.isoformat(),
        "items": {
            club: item(
                name,
                {HEAD_COACH: coaches.get(club, []), HOME_VENUE: [claim(f"{club}$home", grounds[club])]},
                revision,
            )
            for club, name in CLUBS.items()
        }
        | {
            ground: item(
                name,
                {
                    COORDINATES: [claim(f"{ground}$place", {"latitude": 51.5, "longitude": -0.1})],
                    CAPACITY: [claim(f"{ground}$now", 60000.0), claim(f"{ground}$2021", 59000.0, on="2021")],
                    OPENED: [claim(f"{ground}$open", when("1990"))],
                },
            )
            for ground, name in GROUNDS.items()
        }
        | dict(people or {})
        | dict(items or {}),
    }
    return read_snapshot(json.dumps(document).encode())


def person(name: str, *statements: Mapping[str, Any], revision: int = 1) -> dict[str, Any]:
    return item(name, {COACH_OF: statements}, revision)


def review(**changes: Any) -> Review:
    teams = [
        {"name": name, "country": "ENG", "item": club, "grounds": [ground]}
        for (club, name), ground in zip(CLUBS.items(), GROUNDS, strict=False)
    ]
    for team in teams:
        team |= changes.get("teams", {}).get(team["item"], {})
    document = {
        "snapshot": {"file": "test.json", "sha256": sha256(b"test").hexdigest()},
        "teams": teams,
        "finals": changes.get("finals", []),
        "statements": {"accepted": changes.get("accepted", {}), "refused": changes.get("refused", {})},
        "groundCheck": {
            "checkedOn": date(2026, 12, 27).isoformat(),
            "articles": [
                {"competition": competition, "season": 2024, "title": "Test", "revision": 7}
                for competition in ("premier-league", "champions-league")
            ],
            "exceptions": changes.get("exceptions", []),
            "movedMatches": changes.get("moved", []),
        },
    }
    return parse_review(document)
