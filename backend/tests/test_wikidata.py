"""The Wikidata reader, the review list and the downloader (no database, no network)."""

import json
from collections.abc import Mapping
from datetime import UTC, date, datetime
from io import StringIO
from pathlib import Path
from typing import Any

import httpx2
import pytest
import wikidata_support as wd
from wikidata_support import CHELSEA, claim, person, snapshot, when

from app.canonical.fetch_wikidata import API, PoliteClient, fetch_snapshot, main
from app.canonical.ingestion import IngestionError
from app.canonical.reference import ALL_SEASONS
from app.canonical.spells import group, preferred
from app.canonical.wikidata import (
    COACH_OF,
    HEAD_COACH,
    HOME_VENUE,
    LOCATION,
    DateRange,
    coaching_statements,
    date_range,
    load_snapshot,
)
from app.canonical.wikidata_review import read_review
from app.football.http import create_http_client

REVIEW_FILE = Path(__file__).parent.parent / "app" / "canonical" / "wikidata_review.json"


# ---- dates ----


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2024-02-29", (date(2024, 2, 29), date(2024, 2, 29))),
        ("2024-02", (date(2024, 2, 1), date(2024, 2, 29))),
        ("2023-12", (date(2023, 12, 1), date(2023, 12, 31))),
        ("2024", (date(2024, 1, 1), date(2024, 12, 31))),
    ],
)
def test_a_date_is_every_day_it_can_mean(value: str, expected: tuple[date, date]) -> None:
    assert date_range(when(value)) == DateRange(*expected)


# ---- spells ----


def coach_spells(club: list[dict[str, Any]], own: list[dict[str, Any]]) -> list[list[str]]:
    data = snapshot({CHELSEA: club}, {"Q100": person("Ann Smith", *own)})
    return [[s.id for s in spell] for spell in group(coaching_statements(data, [CHELSEA]))]


def test_the_statements_of_both_pages_about_one_spell_are_one_spell() -> None:
    club = [claim("t1", "Q100", "2019-07-01", "2021-05-31"), claim("t2", "Q100", "2024-01-05")]
    own = [
        claim("p1", CHELSEA, "2019", "2021"),
        claim("p2", CHELSEA, "2024-01-08"),
        claim("p3", CHELSEA, "2015", "2016"),
    ]
    assert sorted(coach_spells(club, own)) == [["p3"], ["t1", "p1"], ["t2", "p2"]]


def test_the_more_complete_and_precise_statement_is_used() -> None:
    club = [claim("t1", "Q100", "2019", "2021")]
    own = [claim("p1", CHELSEA, "2019-07-01", "2021-05-31")]
    data = snapshot({CHELSEA: club}, {"Q100": person("Ann Smith", *own)})
    [spell] = group(coaching_statements(data, [CHELSEA]))
    assert preferred(spell).id == "p1"


# ---- the review list ----


def test_the_review_list_is_complete() -> None:
    review = read_review()
    assert len(review.teams) == len(set(review.teams.values())) == 177
    assert set(review.articles) == {(season.competition, season.start_year) for season in ALL_SEASONS}
    assert len(review.finals) == 6
    assert len(review.snapshot_sha256) == 64
    assert not set(review.accepted) & set(review.refused)


@pytest.mark.parametrize("list_name", ["accepted", "refused"])
def test_every_decision_has_a_reason(list_name: str) -> None:
    document = json.loads(REVIEW_FILE.read_text(encoding="utf-8"))
    assert all(len(reason) > 20 for reason in document["statements"][list_name].values())


def test_a_snapshot_with_another_checksum_is_refused(tmp_path: Path) -> None:
    file = tmp_path / "snapshot.json"
    file.write_bytes(b"{}")
    with pytest.raises(IngestionError):
        load_snapshot(file, "0" * 64)


# ---- the downloader ----

NOW = datetime(2026, 12, 27, 12, tzinfo=UTC)


def snak(value: Any) -> dict[str, Any]:
    return {"snaktype": "value", "datavalue": {"value": value}} if value is not None else {"snaktype": "somevalue"}


def raw_claim(
    identifier: str, value: Any, start: str | None = None, end: str | None = None, *, url: str | None = None
) -> dict[str, Any]:
    stated: dict[str, Any] = {"id": identifier, "rank": "normal", "mainsnak": snak({"id": value})}
    if start is not None:
        stated["qualifiers"] = {"P580": [snak(when(start) | {"calendarmodel": "x"})], "P9999": [snak("left out")]}
    if end is not None:
        stated["qualifiers"]["P582"] = [snak(when(end))]
    if url is not None:
        stated["references"] = [{"snaks": {"P854": [snak(url)]}}]
    return stated


def raw_item(identifier: str, claims: Mapping[str, Any], label: str = "Name") -> dict[str, Any]:
    return {
        "id": identifier,
        "lastrevid": 5,
        "modified": "2026-12-01T00:00:00Z",
        "labels": {"en": {"language": "en", "value": label}},
        "aliases": {"en": [{"language": "en", "value": "Other"}]},
        "claims": claims,
    }


RAW = {
    wd.ARSENAL: raw_item(wd.ARSENAL, {HOME_VENUE: [raw_claim("h1", "Q11")]}),
    CHELSEA: raw_item(
        CHELSEA,
        {HEAD_COACH: [raw_claim("s1", "Q100", "2023-07-01", url="https://example.org/a"),
                     raw_claim("s2", "Q109", "1950", "1952")],
         HOME_VENUE: [raw_claim("h2", "Q12")], "P9999": []},
    ),
    wd.EVERTON: raw_item(wd.EVERTON, {HOME_VENUE: [raw_claim("h3", "Q13")]}),
    "Q100": raw_item("Q100", {}, "Ann Smith"),
    "Q109": raw_item("Q109", {}, "Long Ago"),
    "Q103": raw_item("Q103", {COACH_OF: [raw_claim("p1", wd.EVERTON, "2024")]}, "Only Here"),
    "Q50": raw_item("Q50", {LOCATION: [raw_claim("f1", "Q14")]}),
    **{ground: raw_item(ground, {}, name) for ground, name in wd.GROUNDS.items()},
}  # fmt: skip


def answer(parameters: Mapping[str, str]) -> dict[str, Any]:
    if parameters["action"] == "query":
        return {"query": {"searchinfo": {"totalhits": 1}, "search": [{"title": "Q103"}]}}
    return {"entities": {key: RAW.get(key, {"id": key, "missing": ""}) for key in parameters["ids"].split("|")}}


def test_a_snapshot_keeps_what_the_import_needs() -> None:
    review = wd.review(finals=[{"season": 2024, "item": "Q50", "ground": "Q14"}])
    document = fetch_snapshot(answer, review, NOW)
    # Coaches of the imported seasons only: Q109 was in charge long before.
    assert set(document["items"]) == {*wd.CLUBS, "Q100", "Q103", "Q50", "Q11", "Q12", "Q13", "Q14"}
    chelsea = document["items"][CHELSEA]
    assert set(chelsea["claims"]) == {HEAD_COACH, HOME_VENUE}
    assert chelsea["claims"][HEAD_COACH][0] == claim("s1", "Q100", "2023-07-01") | {"url": "https://example.org/a"}


def test_a_deleted_or_merged_item_stops_the_download() -> None:
    review = wd.review(finals=[{"season": 2024, "item": "Q51", "ground": None}])
    with pytest.raises(IngestionError, match="Q51 was deleted or merged"):
        fetch_snapshot(answer, review, NOW)


def polite(replies: list[httpx2.Response]) -> tuple[PoliteClient, list[httpx2.Request], list[float]]:
    requests: list[httpx2.Request] = []
    waits: list[float] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return replies[len(requests) - 1]

    client = create_http_client(transport=httpx2.MockTransport(handle))
    return PoliteClient(client, waits.append), requests, waits


def test_requests_are_spaced_anonymous_and_wait_as_told() -> None:
    client, requests, waits = polite([
        httpx2.Response(200, json={"n": 1}),
        httpx2.Response(429, headers={"Retry-After": "40"}),
        httpx2.Response(200, json={"error": {"code": "busy"}}),
        httpx2.Response(200, json={"n": 2}),
    ])  # fmt: skip
    assert client.get({"action": "a"}) == {"n": 1}
    assert client.get({"action": "b"}) == {"n": 2}
    assert waits == [7, 40, 7, 30, 7]
    assert {str(request.url.copy_with(query=None)) for request in requests} == {API}
    assert {request.headers["User-Agent"] for request in requests} == {
        "football-history-snapshot/1.0 (generic research client)"
    }
    assert "authorization" not in requests[0].headers


@pytest.mark.parametrize(
    ("replies", "message"),
    [
        ([httpx2.Response(429, headers={"Retry-After": "900"})], "asks to wait 900 seconds"),
        ([httpx2.Response(500)], "HTTP 500"),
        ([httpx2.Response(503, headers={"Retry-After": "1"})] * 5, "did not answer"),
    ],
)
def test_a_server_in_trouble_is_left_alone(replies: list[httpx2.Response], message: str) -> None:
    client, requests, _waits = polite(replies)
    with pytest.raises(IngestionError, match=message):
        client.get({"action": "a"})
    assert len(requests) == len(replies)


def test_a_snapshot_is_never_overwritten(tmp_path: Path) -> None:
    file, output = tmp_path / "old.json", StringIO()
    file.write_bytes(b"old")
    assert main(["--to", str(file)], stdout=output) == 1
    assert output.getvalue().startswith("Refused: the file exists")
    assert file.read_bytes() == b"old"
