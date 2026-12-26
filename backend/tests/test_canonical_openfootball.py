"""Reading the openfootball files: every form they use, and a refusal for every form they do not."""

import json
from datetime import UTC, date, datetime, time
from hashlib import sha256
from pathlib import Path
from typing import Any

import httpx2
import pytest

from app.canonical.availability import Availability
from app.canonical.fixtures import Observation, result_observation, schedule_observation
from app.canonical.import_openfootball import _downloader, read_teams
from app.canonical.ingestion import IngestionError
from app.canonical.openfootball import (
    SourceFile,
    SourceMatch,
    collect_file,
    read_football_txt,
    read_league_json,
    read_manifest,
    read_matches,
    read_supplements,
)

# ---- leagues (JSON) ----


def league(**changes: Any) -> SourceMatch:
    entry = {
        "round": "Matchday 3",
        "date": "2024-09-14",
        "time": "15:00",
        "team1": "Home FC",
        "team2": "Away FC",
        "score": {"ht": [1, 0], "ft": [2, 1]},
    } | changes
    present = {key: value for key, value in entry.items() if value is not None}
    [match] = read_league_json(json.dumps({"name": "x", "matches": [present]}), "ENG")
    return match


def test_a_league_match_is_read() -> None:
    assert league() == SourceMatch(
        stage="regular-season",
        home=("ENG", "Home FC"),
        away=("ENG", "Away FC"),
        round_label="Matchday 3",
        matchday=3,
        group_label=None,
        day=date(2024, 9, 14),
        clock=time(15),
        clock_carried=False,
        outcome="played",
        half_time=(1, 0),
        full_time=(2, 1),
    )


def test_what_a_league_file_leaves_out_stays_unknown() -> None:
    # A goalless match has no half-time score in the files. It follows from the result, but the
    # source does not state it, so it is not filled in.
    goalless: list[Any] = [{"ft": [0, 0]}, [0, 0]]
    for score in goalless:
        match = league(score=score)
        assert (match.outcome, match.half_time, match.full_time) == ("played", None, (0, 0))
    missing: list[Any] = [{}, None]
    for score in missing:
        match = league(score=score)
        assert (match.outcome, match.half_time, match.full_time) == ("not_reported", None, None)
    assert (league(time=None).day, league(time=None).clock) == (date(2024, 9, 14), None)
    assert (league(date=None, time=None).day, league(date=None, time=None).clock) == (None, None)


def test_awarded_and_cancelled_matches() -> None:
    awarded = league(status="awarded", score={"ft": [0, 2]})
    assert (awarded.outcome, awarded.full_time) == ("awarded", (0, 2))
    cancelled = league(status="canceled", score=None)
    assert (cancelled.outcome, cancelled.full_time) == ("cancelled", None)


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "postponed"},
        {"status": "awarded", "score": None},
        {"status": "canceled"},
        {"score": {"ht": [1, 0]}},
        {"score": {"ft": [1, 0], "et": [2, 0]}},
        {"score": {"ft": [1]}},
        {"score": {"ft": ["1", "0"]}},
        {"score": {"ft": [-1, 0]}},
        {"score": {"ft": [True, 0]}},
        {"score": "2-1"},
        {"goals1": []},
    ],
)
def test_an_unknown_league_form_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(IngestionError):
        league(**changes)


# ---- Champions League (Football.TXT) ----

CUP = """= UEFA Champions League 2020/21

# Matches    9

\u25aa Group A
  Wed Oct 21 2020
    18:55  FC Salzburg (AUT)   v Lokomotiv (RUS)  2-2 (1-1)
    21:00  Bayern (GER)        v Atl\u00e9tico (ESP)    4-0 (2-0)
           Real (ESP)          v Shakhtar (UKR)   0-0
  Tue Jan 5
           Real (ESP)          v Inter (ITA)      3-2 (2-1)

\u25aa Group, Matchday 6
  Wed Dec 9
    21:00  A (ESP)  v B (UKR)  1-0 (0-0)

\u25aa League, Matchday 8
  Wed Jan 27
    21:00  A (ESP)  v C (UKR)  1-0 (0-0)

\u25aa Playoffs, Matchday 1
  Tue Feb 16
    21:00  A (ESP)  v D (UKR)  1-0 (0-0)

\u25aa Finals, Round of 16
  Tue Mar 9
    21:00  Juventus (ITA)      v Porto (POR)      3-2 a.e.t. (2-1, 0-1)

\u25aa Final
  Sat May 29
    21:00  A (ESP)  v E (ENG)  4-2 pen. 1-1 a.e.t. (1-1, 0-1)
"""


def test_a_cup_file_is_read() -> None:
    matches = read_football_txt(CUP, 2020)
    assert [(match.stage, match.group_label, match.matchday) for match in matches] == [
        ("group-stage", "A", None),
        ("group-stage", "A", None),
        ("group-stage", "A", None),
        ("group-stage", "A", None),
        ("group-stage", None, 6),
        ("league-phase", None, 8),
        ("knockout-play-offs", None, 1),
        ("round-of-16", None, None),
        ("final", None, None),
    ]
    # The year follows from the season. A missing time is the one of the match before, on the same day.
    assert [(match.day, match.clock, match.clock_carried) for match in matches[:4]] == [
        (date(2020, 10, 21), time(18, 55), False),
        (date(2020, 10, 21), time(21), False),
        (date(2020, 10, 21), time(21), True),
        (date(2021, 1, 5), None, False),
    ]
    assert matches[1].away == ("ESP", "Atl\u00e9tico")


def test_scores_after_90_minutes_extra_time_and_penalties_are_kept_apart() -> None:
    matches = read_football_txt(CUP, 2020)

    def scores(match: SourceMatch) -> tuple[Any, ...]:
        return match.half_time, match.full_time, match.extra_time, match.penalties

    assert scores(matches[0]) == ((1, 1), (2, 2), None, None)
    assert scores(matches[2]) == (None, (0, 0), None, None)
    assert scores(matches[7]) == ((0, 1), (2, 1), (3, 2), None)
    assert scores(matches[8]) == ((0, 1), (1, 1), (1, 1), (4, 2))


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("\u25aa Group A", "\u25aa Third-place match"),
        ("Wed Oct 21 2020", "Thu Oct 21 2020"),  # not that weekday
        ("Wed Oct 21 2020", "Thu Oct 21 2021"),  # not that season
        ("0-0\n", "\n"),
        ("0-0\n", "0-0 abandoned\n"),
        ("4-2 pen. 1-1 a.e.t. (1-1, 0-1)", "4-2 pen. 1-1 (0-1)"),
        ("(2-1, 0-1)", "(2-1)"),
        ("(UKR)   0-0", "        0-0"),
        ("  Wed Oct 21 2020\n", ""),
    ],
)
def test_an_unknown_cup_form_is_refused(before: str, after: str) -> None:
    assert before in CUP
    with pytest.raises(IngestionError):
        read_football_txt(CUP.replace(before, after, 1), 2020)


# ---- checksums, counts and downloads ----


def source_file(content: bytes, **changes: Any) -> SourceFile:
    values: dict[str, Any] = {
        "competition": "premier-league",
        "start_year": 2024,
        "repository": "football.json",
        "revision": "abc",
        "committed_at": datetime(2026, 1, 1, tzinfo=UTC),
        "path": "2024-25/en.1.json",
        "sha256": sha256(content).hexdigest(),
        "teams": 2,
        "matches": 1,
        "with_score": 1,
        "stages": {"regular-season": 1},
    }
    return SourceFile(**(values | changes))


ONE_MATCH = json.dumps(
    {"matches": [{"date": "2024-09-14", "team1": "A", "team2": "B", "score": {"ft": [1, 0]}}]}
).encode()


def test_a_file_must_be_what_the_manifest_describes() -> None:
    assert len(read_matches(source_file(ONE_MATCH), ONE_MATCH, "ENG")) == 1
    for changes in ({"matches": 2}, {"teams": 3}, {"with_score": 0}, {"stages": {"final": 1}}, {"sha256": "0" * 64}):
        with pytest.raises(IngestionError):
            read_matches(source_file(ONE_MATCH, **changes), ONE_MATCH, "ENG")


def test_the_same_match_twice_is_refused() -> None:
    document = json.loads(ONE_MATCH)
    twice = json.dumps({"matches": document["matches"] * 2}).encode()
    file = source_file(twice, matches=2, with_score=2, stages={"regular-season": 2})
    with pytest.raises(IngestionError, match="twice"):
        read_matches(file, twice, "ENG")


def test_a_file_is_downloaded_once_and_only_kept_with_the_right_checksum(tmp_path: Path) -> None:
    file = source_file(ONE_MATCH)
    asked: list[str] = []

    def download(url: str) -> bytes:
        asked.append(url)
        return ONE_MATCH

    assert collect_file(file, tmp_path, download) == ONE_MATCH == collect_file(file, tmp_path, download)
    assert asked == ["https://raw.githubusercontent.com/openfootball/football.json/abc/2024-25/en.1.json"]

    other = source_file(b"{}", path="other.json")
    with pytest.raises(IngestionError, match="checksum"):
        collect_file(other, tmp_path, download)
    assert not (tmp_path / "football.json" / "other.json").exists()
    (tmp_path / "football.json" / "2024-25" / "en.1.json").write_bytes(b"changed on disk")
    with pytest.raises(IngestionError, match="checksum"):
        collect_file(file, tmp_path, download)


def test_a_failed_download_stops_the_import() -> None:
    def respond(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/down":
            raise httpx2.ConnectError("no route")
        return httpx2.Response(404 if request.url.path == "/missing" else 200, content=b"content")

    with httpx2.Client(transport=httpx2.MockTransport(respond)) as client:
        download = _downloader(client)
        assert download("https://example.org/file") == b"content"
        for path in ("missing", "down"):
            with pytest.raises(IngestionError, match=path):
                download(f"https://example.org/{path}")


LEAGUE_TXT = """= Italy | Serie A 2024/25

\u25aa Matchday 38
  Fri May 23
    20:45  Como 1907               v FC Internazionale Milano  0-2 (0-1)
           SSC Napoli              v Cagliari Calcio           2-0 (1-0)
  Sun May 25 2025
    20:45  Torino FC               v AS Roma                   0-0
"""


def test_a_league_file_in_the_text_format_is_read() -> None:
    first, second, third = read_football_txt(LEAGUE_TXT, 2024, "ITA")
    assert (first.stage, first.matchday, first.group_label) == ("regular-season", 38, None)
    assert (first.home, first.away) == (("ITA", "Como 1907"), ("ITA", "FC Internazionale Milano"))
    assert (first.day, first.clock, first.half_time, first.full_time) == (
        date(2025, 5, 23),
        time(20, 45),
        (0, 1),
        (0, 2),
    )
    assert (second.clock, second.clock_carried) == (time(20, 45), True)
    assert (third.day, third.half_time, third.full_time) == (date(2025, 5, 25), None, (0, 0))
    for heading in ("Quarterfinals", "Matchday", "Matchday 38, Group A"):
        with pytest.raises(IngestionError):
            read_football_txt(LEAGUE_TXT.replace("Matchday 38", heading), 2024, "ITA")


def test_a_supplement_belongs_to_a_season_that_lacks_results() -> None:
    files = {(file.competition, file.start_year): file for file in read_manifest()}
    [supplement] = read_supplements()
    season = files[supplement.file.competition, supplement.file.start_year]
    assert supplement.supplies == season.matches - season.with_score == 10
    assert (supplement.file.matches, supplement.file.teams) == (season.matches, season.teams)
    assert len(supplement.file.revision) == 40


def test_every_manifest_file_has_a_fixed_revision() -> None:
    files = read_manifest()
    assert len({file.locator for file in files}) == 36
    assert sum(file.matches for file in files) == 11_612
    for file in files:
        assert len(file.revision) == 40
        assert file.revision in file.url
        assert file.committed_at.tzinfo is not None
        assert sum(file.stages.values()) == file.matches


# ---- the reviewed team list ----


def test_the_team_list_is_unambiguous() -> None:
    teams = read_teams()["teams"]
    assert len(teams) == 177
    spellings = [(spelling["country"], spelling["name"]) for team in teams for spelling in team["spellings"]]
    assert len(spellings) == len(set(spellings)) == 202
    assert len({(team["country"], team["name"]) for team in teams}) == len(teams)
    for team in teams:
        assert team["name"] in {spelling["name"] for spelling in team["spellings"]}
        assert all(spelling["evidence"] for spelling in team["spellings"])
    decided = {s["name"] for team in teams for s in team["spellings"] if s["method"] == "reviewed"}
    assert decided == {"Olympiakos Piraeus", "Paphos FC"}
    # Monaco plays in the French league and is listed under its own country in the Champions League.
    [monaco] = [team for team in teams if "Monaco" in team["name"]]
    assert monaco["country"] == "FRA"
    assert {spelling["country"] for spelling in monaco["spellings"]} == {"FRA", "MCO"}


# ---- when a fact was known ----


def schedule(day: date | None, clock: time | None, zone: str = "Europe/London", carried: bool = False) -> Observation:
    return schedule_observation(
        day=day, clock=clock, carried=carried, time_zone=zone, round_label=None, matchday=None, group_label=None
    )


def test_a_kick_off_keeps_the_precision_of_its_source() -> None:
    summer = schedule(date(2024, 8, 17), time(15))
    winter = schedule(date(2024, 12, 14), time(15))
    assert summer.values["kickoff_at"] == datetime(2024, 8, 17, 14, tzinfo=UTC)  # summer time
    assert winter.values["kickoff_at"] == datetime(2024, 12, 14, 15, tzinfo=UTC)
    assert summer.values["kickoff_precision"] == "time"
    assert schedule(date(2024, 8, 17), time(21), carried=True).values["kickoff_precision"] == "time_carried"

    only_day = schedule(date(2024, 8, 17), None)
    assert only_day.values["kickoff_precision"] == "date"
    assert only_day.values["kickoff_at"] is only_day.values["kickoff_time"] is None

    nothing = schedule(None, None)
    assert nothing.values["kickoff_precision"] == "unknown"
    assert (nothing.availability, nothing.available_at) == (Availability.UNKNOWN, None)


def test_a_schedule_counts_as_known_from_the_match_day() -> None:
    known = schedule(date(2024, 8, 17), time(21), "Europe/Madrid")
    assert known.availability is Availability.RECONSTRUCTED
    assert known.available_at == datetime(2024, 8, 16, 22, tzinfo=UTC)  # midnight in Madrid


def test_a_result_is_never_known_before_the_match_can_be_over() -> None:
    def known(outcome: str, kickoff: Observation) -> tuple[Availability, datetime | None]:
        score = (1, 0) if outcome in ("played", "awarded") else None
        result = result_observation(outcome, kickoff, time_zone="Europe/London", full_time=score)
        return result.availability, result.available_at

    with_time = schedule(date(2024, 12, 14), time(15))
    assert known("played", with_time) == (Availability.RECONSTRUCTED, datetime(2024, 12, 14, 18, tzinfo=UTC))
    only_day = schedule(date(2024, 12, 14), None)
    assert known("played", only_day) == (Availability.RECONSTRUCTED, datetime(2024, 12, 15, 3, tzinfo=UTC))
    assert known("played", schedule(None, None)) == (Availability.UNKNOWN, None)
    # The decision to award or cancel a match comes later, and the source does not say when.
    for outcome in ("awarded", "cancelled", "not_reported"):
        assert known(outcome, with_time) == (Availability.UNKNOWN, None)
