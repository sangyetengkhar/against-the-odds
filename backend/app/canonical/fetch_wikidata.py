"""Downloads a new Wikidata snapshot: the clubs of the review list, their coaches and their grounds.

Run from backend/:

    uv run --locked python -m app.canonical.fetch_wikidata --to <new file>

It needs no account and writes only that file. Wikidata's data is CC0. The public API is asked for
50 items at a time, one request every seven seconds, which keeps to Wikimedia's limit of 10 requests
a minute for clients that give no contact address. A full snapshot takes about ten minutes.

The snapshot keeps only the properties we use. A new snapshot is imported after its checksum and the
review list (wikidata_review.json) are updated; the older one stays as it is.
"""

import argparse
import json
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, Final, TextIO

import httpx2

from app.canonical.ingestion import IngestionError
from app.canonical.wikidata import (
    CAPACITY,
    COACH_OF,
    COORDINATES,
    END,
    HEAD_COACH,
    HOME_VENUE,
    LOCATION,
    OCCUPANT,
    OFFICIAL_NAME,
    OPENED,
    POINT_IN_TIME,
    REFERENCE_URL,
    ROLES,
    START,
    STATED_IN,
    period,
)
from app.canonical.wikidata_review import FIRST_DAY, LAST_DAY, Review, read_review
from app.football.http import create_http_client

API: Final = "https://www.wikidata.org/w/api.php"
# Generic on purpose: no project, person or address is named.
USER_AGENT: Final = "football-history-snapshot/1.0 (generic research client)"
SECONDS_BETWEEN_REQUESTS: Final = 7.0
LONGEST_WAIT: Final = 120
ATTEMPTS: Final = 5
ITEMS_PER_REQUEST: Final = 50
CLUBS_PER_SEARCH: Final = 14  # a search text may have 300 characters

_CLUB: Final = (HEAD_COACH, HOME_VENUE)
_PERSON: Final = (COACH_OF,)
_VENUE: Final = (OCCUPANT, COORDINATES, CAPACITY, OFFICIAL_NAME, OPENED)
_MATCH: Final = (LOCATION, POINT_IN_TIME)
_QUALIFIERS: Final = (START, END, POINT_IN_TIME, *ROLES)

Get = Callable[[Mapping[str, str]], dict[str, Any]]


def fetch_snapshot(get: Get, review: Review, now: datetime) -> dict[str, Any]:
    clubs = _items(get, review.teams.values(), _CLUB)
    people = {
        claim["value"] for club in clubs.values() for claim in club["claims"].get(HEAD_COACH, []) if claim["value"]
    }
    coaches = _items(get, people | _coaches_of(get, sorted(clubs)), _PERSON)
    current = {
        claim["value"]
        for club in clubs.values()
        for claim in club["claims"].get(HEAD_COACH, [])
        if claim["value"] and period(claim).overlaps(FIRST_DAY, LAST_DAY)
    }
    kept = {
        identifier: coach
        for identifier, coach in coaches.items()
        if identifier in current or _coached_in_time(coach, set(clubs))
    }
    matches = _items(get, review.finals, _MATCH)
    places = {
        claim["value"] for match in matches.values() for claim in match["claims"].get(LOCATION, []) if claim["value"]
    }
    venues = _items(get, set(review.grounds) | places, _VENUE)
    items = clubs | kept | matches | venues
    return {"retrievedAt": now.isoformat(timespec="seconds"), "items": {key: items[key] for key in sorted(items)}}


def _coaches_of(get: Get, clubs: Sequence[str]) -> set[str]:
    """The coaches whose own item names one of the clubs. Some clubs' items list hardly any."""
    found: set[str] = set()
    for start in range(0, len(clubs), CLUBS_PER_SEARCH):
        wanted = "|".join(f"{COACH_OF}={club}" for club in clubs[start : start + CLUBS_PER_SEARCH])
        query = {
            "action": "query", "list": "search", "srsearch": f"haswbstatement:{wanted}", "srnamespace": "0",
            "srlimit": "500", "srprop": "", "srinfo": "totalhits",
        }  # fmt: skip
        offset = 0
        while True:
            answer = get(query | {"sroffset": str(offset)})
            hits = answer["query"]["search"]
            found |= {hit["title"] for hit in hits}
            offset += len(hits)
            if not hits or offset >= answer["query"]["searchinfo"]["totalhits"]:
                break
    return found


def _coached_in_time(coach: Mapping[str, Any], clubs: set[str]) -> bool:
    """Whether a dated statement of the coach's item may fall in the imported seasons."""
    for claim in coach["claims"].get(COACH_OF, []):
        stated = period(claim)
        if claim["value"] in clubs and (stated.start or stated.end) and stated.overlaps(FIRST_DAY, LAST_DAY):
            return True
    return False


def _items(get: Get, identifiers: Iterable[str], properties: Sequence[str]) -> dict[str, Any]:
    wanted = sorted(set(identifiers))
    found: dict[str, Any] = {}
    for start in range(0, len(wanted), ITEMS_PER_REQUEST):
        part = wanted[start : start + ITEMS_PER_REQUEST]
        answer = get({
            "action": "wbgetentities", "ids": "|".join(part), "props": "info|labels|aliases|claims",
            "languages": "en|mul",
        })  # fmt: skip
        for identifier in part:
            item = answer["entities"].get(identifier)
            if item is None or "missing" in item or item["id"] != identifier:
                raise IngestionError(f"Wikidata's {identifier} was deleted or merged: review it")
            found[identifier] = _trim(item, properties)
    return found


def _trim(item: Mapping[str, Any], properties: Sequence[str]) -> dict[str, Any]:
    labels, aliases = item.get("labels", {}), item.get("aliases", {})
    label = labels.get("en") or labels.get("mul") or {"value": item["id"]}
    return {
        "revision": item["lastrevid"],
        "modified": item["modified"],
        "label": label["value"].strip(),
        "aliases": sorted(
            {alias["value"].strip() for language in ("en", "mul") for alias in aliases.get(language, [])}
        ),
        "claims": {
            name: [_claim(claim) for claim in item["claims"][name]] for name in properties if name in item["claims"]
        },
    }


def _claim(claim: Mapping[str, Any]) -> dict[str, Any]:
    references = [reference["snaks"] for reference in claim.get("references", [])]
    real = [snaks for snaks in references if STATED_IN in snaks or REFERENCE_URL in snaks]
    urls = [_value(snak) for snaks in real for snak in snaks.get(REFERENCE_URL, [])]
    qualifiers = claim.get("qualifiers", {})
    return {
        "id": claim["id"],
        "rank": claim["rank"],
        "value": _value(claim["mainsnak"]),
        "qualifiers": {name: [_value(snak) for snak in qualifiers[name]] for name in _QUALIFIERS if name in qualifiers},
        "evidence": "referenced" if real else "wikipedia" if references else "none",
        "url": next((url for url in urls if isinstance(url, str)), None),
    }


def _value(snak: Mapping[str, Any]) -> Any:
    """The value in its simplest form; None for "unknown value" and "no value"."""
    if snak["snaktype"] != "value":
        return None
    value = snak["datavalue"]["value"]
    if not isinstance(value, Mapping):
        return value
    if "id" in value:
        return value["id"]
    if "time" in value:
        return {"time": value["time"], "precision": value["precision"]}
    if "amount" in value:
        return float(value["amount"])
    if "latitude" in value:
        return {"latitude": value["latitude"], "longitude": value["longitude"]}
    return {"text": value["text"], "language": value["language"]}


# ---- requests ----


class PoliteClient:
    """One request at a time with a pause in between; waits as long as the server asks, up to a limit."""

    def __init__(self, client: httpx2.Client, sleep: Callable[[float], None] = time.sleep) -> None:
        self._client = client
        self._sleep = sleep
        self._started = False

    def get(self, parameters: Mapping[str, str]) -> dict[str, Any]:
        for _attempt in range(ATTEMPTS):
            if self._started:
                self._sleep(SECONDS_BETWEEN_REQUESTS)
            self._started = True
            try:
                response = self._client.get(
                    API, params={**parameters, "format": "json"}, headers={"User-Agent": USER_AGENT}
                )
            except httpx2.TransportError:
                continue
            if response.status_code in (429, 503):
                wait = response.headers.get("Retry-After", "30")
                seconds = int(wait) if wait.isdecimal() else LONGEST_WAIT
                if seconds > LONGEST_WAIT:
                    raise IngestionError(f"Wikidata asks to wait {seconds} seconds: try again later")
                self._sleep(seconds)
                continue
            if response.status_code != httpx2.codes.OK:
                raise IngestionError(f"Wikidata answered with HTTP {response.status_code}")
            answer: dict[str, Any] = response.json()
            if "error" not in answer:
                return answer
            self._sleep(30)  # such as "search is too busy at the moment"
        raise IngestionError("Wikidata did not answer")


def main(arguments: Sequence[str] | None = None, *, stdout: TextIO = sys.stdout) -> int:
    parser = argparse.ArgumentParser(description="Downloads a new Wikidata snapshot.")
    parser.add_argument("--to", type=Path, required=True, help="the file to write; it must not exist")
    options = parser.parse_args(arguments)
    if options.to.exists():
        print("Refused: the file exists, and a snapshot is never overwritten.", file=stdout)
        return 1
    try:
        with create_http_client() as client:
            document = fetch_snapshot(PoliteClient(client).get, read_review(), datetime.now(UTC))
    except IngestionError as error:
        print(f"failed: {error}", file=stdout)
        return 1
    content = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    options.to.parent.mkdir(parents=True, exist_ok=True)
    options.to.write_bytes(content)
    print(f"{len(document['items'])} items, sha256 {sha256(content).hexdigest()}", file=stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
