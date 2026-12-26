"""Reads the pinned openfootball files: exactly those of the manifest, and nothing unexpected.

Two formats: JSON for the leagues, Football.TXT for the Champions League and for the files that only
supply results the JSON files lack. Both readers are
strict. A key, status, heading, date or score they do not know stops the import, because a guess
would become data. What the source leaves out stays None.
"""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time
from hashlib import sha256
from pathlib import Path
from typing import Any, Final

from app.canonical.ingestion import IngestionError

SOURCE: Final = "openfootball"
RAW_FILE_URL: Final = "https://raw.githubusercontent.com/openfootball/{repository}/{revision}/{path}"
Score = tuple[int, int]


@dataclass(frozen=True)
class SourceFile:
    """One manifest entry: a file at a fixed revision and what it must contain."""

    competition: str
    start_year: int
    repository: str
    revision: str
    committed_at: datetime
    path: str
    sha256: str
    teams: int
    matches: int
    with_score: int
    stages: dict[str, int]

    @property
    def locator(self) -> str:
        return f"{self.repository}/{self.path}"

    @property
    def url(self) -> str:
        return RAW_FILE_URL.format(repository=self.repository, revision=self.revision, path=self.path)


@dataclass(frozen=True)
class SourceMatch:
    """One match as the file states it."""

    stage: str
    home: tuple[str, str]  # country code, name
    away: tuple[str, str]
    round_label: str | None
    matchday: int | None
    group_label: str | None
    day: date | None
    clock: time | None
    clock_carried: bool  # the file leaves the time out: it is the time of the match before
    outcome: str
    half_time: Score | None = None
    full_time: Score | None = None
    extra_time: Score | None = None
    penalties: Score | None = None


@dataclass(frozen=True)
class Supplement:
    """A second file of a season, used only for results that the season's own file lacks."""

    file: SourceFile
    supplies: int  # how many results


def read_manifest() -> list[SourceFile]:
    manifest = _read_document()
    return [
        _source_file(entry, manifest["revisions"][entry["repository"]], manifest["committedAt"][entry["repository"]])
        for entry in manifest["files"]
    ]


def read_supplements() -> list[Supplement]:
    return [
        Supplement(_source_file(entry, entry["revision"], entry["committedAt"]), entry["supplies"])
        for entry in _read_document()["supplements"]
    ]


def _read_document() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(
        Path(__file__).with_name("openfootball_manifest.json").read_text(encoding="utf-8")
    )
    return document


def _source_file(entry: Mapping[str, Any], revision: str, committed_at: str) -> SourceFile:
    return SourceFile(
        competition=entry["competition"],
        start_year=entry["startYear"],
        repository=entry["repository"],
        revision=revision,
        committed_at=datetime.fromisoformat(committed_at),
        path=entry["path"],
        sha256=entry["sha256"],
        teams=entry["teams"],
        matches=entry["matches"],
        with_score=entry["withScore"],
        stages=entry.get("stages", {"regular-season": entry["matches"]}),
    )


def collect_file(file: SourceFile, folder: Path, download: Callable[[str], bytes]) -> bytes:
    """The file's content from the folder, downloaded into it first if it is not there yet.

    The checksum decides in both cases, and nothing with a wrong one is kept.
    """
    stored = folder / file.repository / file.path
    content = stored.read_bytes() if stored.exists() else download(file.url)
    if sha256(content).hexdigest() != file.sha256:
        raise IngestionError(f"{file.locator} does not have the checksum of the manifest")
    if not stored.exists():
        stored.parent.mkdir(parents=True, exist_ok=True)
        stored.write_bytes(content)
    return content


def read_matches(file: SourceFile, content: bytes, country_code: str | None) -> list[SourceMatch]:
    """The file's matches, checked against the manifest. country_code: of a domestic league."""
    if sha256(content).hexdigest() != file.sha256:
        raise IngestionError(f"{file.locator} does not have the checksum of the manifest")
    text = content.decode("utf-8")
    if file.path.endswith(".json") and country_code:
        matches = read_league_json(text, country_code)
    else:
        matches = read_football_txt(text, file.start_year, country_code)
    _check_against_manifest(file, matches)
    return matches


def _check_against_manifest(file: SourceFile, matches: list[SourceMatch]) -> None:
    stages: dict[str, int] = {}
    for match in matches:
        stages[match.stage] = stages.get(match.stage, 0) + 1
    found = {
        "matches": len(matches),
        "teams": len({team for match in matches for team in (match.home, match.away)}),
        "scores": sum(match.full_time is not None for match in matches),
        "stages": stages,
    }
    expected = {"matches": file.matches, "teams": file.teams, "scores": file.with_score, "stages": file.stages}
    if found != expected:
        raise IngestionError(f"{file.locator}: found {found}, the manifest says {expected}")
    pairs = {(match.stage, match.home, match.away) for match in matches}
    if len(pairs) != len(matches):
        raise IngestionError(f"{file.locator} lists the same match twice")


# ---- JSON (leagues) ----

_MATCH_KEYS: Final = {"round", "date", "time", "team1", "team2", "score", "status"}
_STATUS_OUTCOMES: Final = {"awarded": "awarded", "canceled": "cancelled"}


def read_league_json(text: str, country_code: str) -> list[SourceMatch]:
    document = json.loads(text)
    return [_league_match(entry, country_code) for entry in document["matches"]]


def _league_match(entry: Mapping[str, Any], country_code: str) -> SourceMatch:
    where = f"{entry.get('team1')} v {entry.get('team2')} ({entry.get('round')})"
    if unknown := set(entry) - _MATCH_KEYS:
        raise IngestionError(f"{where}: unknown fields {sorted(unknown)}")
    status = entry.get("status")
    if status is not None and status not in _STATUS_OUTCOMES:
        raise IngestionError(f"{where}: unknown status {status!r}")
    half_time, full_time = _json_score(entry.get("score"), where)
    without_status = "played" if full_time is not None else "not_reported"
    outcome = without_status if status is None else _STATUS_OUTCOMES[status]
    if (full_time is not None) != (outcome in ("played", "awarded")):
        raise IngestionError(f"{where}: the score does not fit the status {status!r}")
    round_label = entry.get("round")
    return SourceMatch(
        stage="regular-season",
        home=(country_code, entry["team1"]),
        away=(country_code, entry["team2"]),
        round_label=round_label,
        matchday=_matchday(round_label),
        group_label=None,
        day=date.fromisoformat(entry["date"]) if entry.get("date") else None,
        clock=time.fromisoformat(entry["time"]) if entry.get("time") else None,
        clock_carried=False,
        outcome=outcome,
        half_time=half_time,
        full_time=full_time,
    )


def _json_score(value: Any, where: str) -> tuple[Score | None, Score | None]:
    """Half-time and full-time. The files write {"ht", "ft"}, {"ft"}, {} or, for some goalless
    matches of 2025-26, only [0, 0]."""
    if value is None or value == {}:
        return None, None
    if isinstance(value, list):
        return None, _json_pair(value, where)
    if not isinstance(value, dict) or not set(value) <= {"ht", "ft"} or "ft" not in value:
        raise IngestionError(f"{where}: unknown score format")
    return _json_pair(value["ht"], where) if "ht" in value else None, _json_pair(value["ft"], where)


def _json_pair(value: Any, where: str) -> Score:
    if not isinstance(value, list) or len(value) != 2 or not all(type(goals) is int and goals >= 0 for goals in value):
        raise IngestionError(f"{where}: unknown score format")
    return value[0], value[1]


# ---- Football.TXT ----

_STAGE_HEADINGS: Final = (
    (re.compile(r"Grupp?e? ?(?P<group>[A-H])|Group (?P<group2>[A-H])"), "group-stage"),
    (re.compile(r"Group, Matchday \d+"), "group-stage"),
    (re.compile(r"League, Matchday \d+"), "league-phase"),
    (re.compile(r"Playoffs, Matchday \d+"), "knockout-play-offs"),
    (re.compile(r"(Finals, )?Round of 16"), "round-of-16"),
    (re.compile(r"(Finals, )?Quarterfinals"), "quarter-finals"),
    (re.compile(r"(Finals, )?Semifinals"), "semi-finals"),
    (re.compile(r"(Finals, )?Final"), "final"),
)
_LEAGUE_HEADING: Final = re.compile(r"Matchday \d+")
_DAY: Final = re.compile(r"(?P<weekday>[A-Z][a-z]{2}) (?P<month>[A-Z][a-z]{2}) (?P<day>\d{1,2})(?: (?P<year>\d{4}))?")
_MATCH: Final = re.compile(
    r"(?:(?P<clock>\d{2}:\d{2}) +)?(?P<home>\S.*?) \((?P<home_country>[A-Z]{3})\) +v "
    r"(?P<away>\S.*?) \((?P<away_country>[A-Z]{3})\) +(?P<score>\S.*)"
)
# In a domestic league no team needs a country.
_LEAGUE_MATCH: Final = re.compile(
    r"(?:(?P<clock>\d{2}:\d{2}) +)?(?P<home>\S.*?) +v (?P<away>\S.*?) +(?P<score>\d+-\d+(?: \(.*\))?)"
)
_SCORE: Final = re.compile(
    r"(?:(?P<pen>\d+-\d+) pen\. )?(?:(?P<aet>\d+-\d+) a\.e\.t\. \((?P<ft90>\d+-\d+), (?P<ht90>\d+-\d+)\)"
    r"|(?P<ft>\d+-\d+)(?: \((?P<ht>\d+-\d+)\))?)"
)
_MONTHS: Final = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def read_football_txt(text: str, start_year: int, country_code: str | None = None) -> list[SourceMatch]:
    """country_code: of a domestic league. Without it, each team states its own.

    A match without a time starts with the match above it. That is how the publisher's own reader
    turns these files into JSON; the match keeps the mark `clock_carried` all the same.
    """
    pattern = _LEAGUE_MATCH if country_code else _MATCH
    matches: list[SourceMatch] = []
    heading: str | None = None
    day: date | None = None
    clock: time | None = None
    for number, line in enumerate(text.splitlines(), start=1):
        content = line.strip()
        if not content or content.startswith(("#", "=")):
            continue
        if content.startswith("\u25aa"):  # a heading: a black small square, then the stage
            heading, day, clock = content.removeprefix("\u25aa").strip(), None, None
            _stage_of(heading, country_code, number)
        elif found := _DAY.fullmatch(content):
            day, clock = _season_day(found, start_year, number), None
        elif (found := pattern.fullmatch(content)) and heading is not None and day is not None:
            stated = found["clock"]
            clock = time.fromisoformat(stated) if stated else clock
            matches.append(_txt_match(found, heading, day, clock, country_code, carried=stated is None, number=number))
        else:
            raise IngestionError(f"Line {number} is not a heading, a date or a match with a score")
    return matches


def _stage_of(heading: str, country_code: str | None, number: int) -> tuple[str, str | None]:
    if country_code and _LEAGUE_HEADING.fullmatch(heading):
        return "regular-season", None
    for pattern, stage in () if country_code else _STAGE_HEADINGS:
        if found := pattern.fullmatch(heading):
            groups = found.groupdict()
            return stage, groups.get("group") or groups.get("group2")
    raise IngestionError(f"Line {number}: unknown heading {heading!r}")


def _season_day(found: re.Match[str], start_year: int, number: int) -> date:
    """Most dates have no year: the season decides it, and the weekday must confirm it."""
    month = _MONTHS.index(found["month"]) + 1
    year = start_year if month >= 7 else start_year + 1
    day = date(year, month, int(found["day"]))
    if day.strftime("%a") != found["weekday"] or (found["year"] and int(found["year"]) != year):
        raise IngestionError(f"Line {number}: the date does not fit the season")
    return day


def _txt_match(
    found: re.Match[str],
    heading: str,
    day: date,
    clock: time | None,
    country_code: str | None,
    *,
    carried: bool,
    number: int,
) -> SourceMatch:
    score = _SCORE.fullmatch(found["score"].strip())
    if score is None or (score["pen"] and not score["aet"]):
        raise IngestionError(f"Line {number}: unknown score format")
    stage, group = _stage_of(heading, country_code, number)
    return SourceMatch(
        stage=stage,
        home=(country_code or found["home_country"], found["home"]),
        away=(country_code or found["away_country"], found["away"]),
        round_label=heading,
        matchday=_matchday(heading),
        group_label=group,
        day=day,
        clock=clock,
        clock_carried=carried and clock is not None,
        outcome="played",
        half_time=_txt_pair(score["ht90"] or score["ht"]),
        full_time=_txt_pair(score["ft90"] or score["ft"]),
        extra_time=_txt_pair(score["aet"]),
        penalties=_txt_pair(score["pen"]),
    )


def _txt_pair(value: str | None) -> Score | None:
    if value is None:
        return None
    home, away = value.split("-")
    return int(home), int(away)


def _matchday(label: str | None) -> int | None:
    found = re.search(r"\bMatchday (\d+)$", label or "")
    return int(found[1]) if found else None
