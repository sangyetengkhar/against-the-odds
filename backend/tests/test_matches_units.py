"""Unit tests for the match endpoints' Express semantics: query parameters, route ids, the
listing's filters and its team order. No database."""

from typing import Any

import pytest

from app.api.request_values import query_value, route_id
from app.errors import AppError
from app.matches import service


def scope(query: str) -> dict[str, Any]:
    return {"query_string": query.encode("latin-1"), "headers": []}


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("", None),
        ("status", ""),
        ("status=", ""),
        ("status=upcoming", "upcoming"),
        ("status=a&status=b", "a,b"),  # String(['a', 'b'])
        ("team=rovers+united", "rovers united"),
        ("team=%C3%A9toile", "\u00e9toile"),
        ("team=%E9toile", "\ufffdtoile"),
        ("team=%ZZ%41", "%ZZA"),
        ("te%61m=x", "x"),  # keys are decoded too
        ("status[]=x", None),  # no bracket syntax in the simple parser
        ("a=1&&team=x&", "x"),
        ("team=a=b", "a=b"),
    ],
)
def test_query_values_are_read_as_express_5_reads_them(query: str, expected: str | None) -> None:
    name = "status" if query.startswith("status") or query == "" else "team"
    assert query_value(scope(query), name) == expected


def test_only_the_first_1000_query_pairs_count() -> None:
    query = "&".join(["x=1"] * 1000 + ["team=late"])
    assert query_value(scope(query), "team") is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1", 1),
        ("2147483647", 2147483647),
        ("1e3", 1000),
        (" 7 ", 7),
        ("0x1f", 31),
        ("0b11", 3),
        ("12.0", 12),
        ("+5", 5),
    ],
)
def test_route_ids_use_javascript_number(text: str, expected: int) -> None:
    assert route_id(text) == expected


@pytest.mark.parametrize("text", ["0", "-1", "1.5", "2147483648", "abc", "Infinity", "NaN", "", " ", "1_000", "\u0661"])
def test_invalid_route_ids_are_400(text: str) -> None:
    with pytest.raises(AppError) as raised:
        route_id(text)
    assert (raised.value.status_code, raised.value.message) == (
        400,
        "The id in the URL must be a positive whole number",
    )


class SeasonStub:
    def __init__(self, matches: list[dict[str, Any]]) -> None:
        self.matches = matches

    def get_season_matches(self) -> dict[str, Any]:
        return {"matches": self.matches, "meta": {"source": "cache"}}


def match(home: str, away: str, status: str = "NS", round_: str | None = "R1") -> dict[str, Any]:
    return {"homeTeam": home, "awayTeam": away, "status": status, "round": round_}


def test_teams_are_sorted_by_utf16_code_units_like_array_sort() -> None:
    # JavaScript compares UTF-16 units: an emoji (D83D DE00) sorts before U+FF21, unlike code points.
    stub = SeasonStub([match("\uff21 Club", "\U0001f600 Club"), match("b", "B", round_=""), match("a", "\u00e9")])
    data, meta = service.list_matches(stub, status=None, team=None, round_=None)  # type: ignore[arg-type]
    assert meta["teams"] == ["B", "a", "b", "\u00e9", "\U0001f600 Club", "\uff21 Club"]
    assert meta["rounds"] == ["R1"]  # empty and missing rounds are left out
    assert list(meta) == ["source", "total", "rounds", "teams"]
    assert meta["total"] == len(data) == 3


def test_filters_and_the_finished_order() -> None:
    matches = [
        match("A", "B", "FT", "R1"),
        match("C", "D", "1H", "R1"),
        match("E", "F", "PST", "R2"),
        match("A", "C", "CANC", "R2"),
    ]
    stub: Any = SeasonStub(matches)
    finished, _meta = service.list_matches(stub, status="Finished", team=None, round_=None)
    assert finished == [matches[3], matches[0]]
    assert service.list_matches(stub, status="live", team=None, round_=None)[0] == [matches[1]]
    assert service.list_matches(stub, status="upcoming", team=" e ", round_=None)[0] == [matches[2]]
    assert service.list_matches(stub, status="other", team=None, round_=" R2 ")[0] == matches[2:]
    assert service.list_matches(stub, status="", team="", round_="")[0] == matches
