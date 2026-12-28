"""The decisions a person made about the Wikidata data (wikidata_review.json).

- teams: which item is which of our clubs, and which of its grounds are its home. Only those grounds
  are imported: items also name training grounds, and two clubs' items name a ground they left.
- finals: the items of the Champions League finals, played at neutral grounds.
- statements: what a rule cannot decide about single statements.
- groundCheck: for every season the English Wikipedia article read to check the home grounds. The
  articles only confirm or contradict a ground that Wikidata states. Nothing is copied from them:
  where they name another ground, we record that ours is wrong and leave the right one open.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Final

# The imported seasons, 2020/21 to 2025/26. Appointments that ended before or began after are left out.
FIRST_DAY: Final = date(2020, 7, 1)
LAST_DAY: Final = date(2026, 6, 30)

TeamKey = tuple[str, str]  # country code and name, as in openfootball_teams.json
SeasonKey = tuple[str, int]  # competition and first year


@dataclass(frozen=True)
class GroundCheck:
    """What the season's article says about one club's ground."""

    result: str  # confirmed, partly or contradicted
    ground: str | None  # the confirmed one
    note: str | None


@dataclass(frozen=True)
class MovedMatch:
    """A match the article places at another ground than the home club's."""

    season: SeasonKey
    home: TeamKey
    away: TeamKey
    note: str


@dataclass(frozen=True)
class Review:
    checked_on: date
    snapshot_sha256: str
    teams: Mapping[TeamKey, str]
    team_grounds: Mapping[TeamKey, tuple[str, ...]]
    temporary: frozenset[tuple[TeamKey, str]]
    left_out: Mapping[TeamKey, str]  # why a ground on the club's item is not imported
    finals: Mapping[str, int]  # item -> first year of the Champions League season whose final it is
    final_grounds: Mapping[str, str | None]  # None: the item names only the city
    accepted: Mapping[str, str]  # statement -> why it is used although only the coach's item has it
    refused: Mapping[str, str]  # statement -> why it is not used
    articles: Mapping[SeasonKey, tuple[str, ...]]
    ground_exceptions: Mapping[tuple[SeasonKey, TeamKey], GroundCheck]
    moved_matches: tuple[MovedMatch, ...]

    @property
    def grounds(self) -> frozenset[str]:
        return frozenset(ground for grounds in self.team_grounds.values() for ground in grounds)

    def ground_check(self, season: SeasonKey, team: TeamKey) -> GroundCheck:
        exception = self.ground_exceptions.get((season, team))
        if exception is not None:
            return exception
        grounds = self.team_grounds[team]
        if len(grounds) != 1:
            raise ValueError(f"{team[1]} has several grounds: the review must say which it used in {season}")
        return GroundCheck("confirmed", grounds[0], None)


def read_review() -> Review:
    return parse_review(json.loads(Path(__file__).with_name("wikidata_review.json").read_text(encoding="utf-8")))


def parse_review(document: Mapping[str, Any]) -> Review:
    teams = document["teams"]
    check = document["groundCheck"]
    articles: dict[SeasonKey, tuple[str, ...]] = {}
    for article in check["articles"]:
        key = (article["competition"], article["season"])
        url = f"https://en.wikipedia.org/w/index.php?oldid={article['revision']}"
        articles[key] = (*articles.get(key, ()), url)
    return Review(
        checked_on=date.fromisoformat(check["checkedOn"]),
        snapshot_sha256=document["snapshot"]["sha256"],
        teams={_team(team): team["item"] for team in teams},
        team_grounds={_team(team): tuple(team["grounds"]) for team in teams},
        temporary=frozenset((_team(team), ground) for team in teams for ground in team.get("temporary", [])),
        left_out={_team(team): team["leftOut"] for team in teams if "leftOut" in team},
        finals={match["item"]: match["season"] for match in document["finals"]},
        final_grounds={match["item"]: match["ground"] for match in document["finals"]},
        accepted=document["statements"]["accepted"],
        refused=document["statements"]["refused"],
        articles=articles,
        ground_exceptions={
            ((exception["competition"], season), _team(exception)): GroundCheck(
                exception["result"], exception.get("ground"), exception.get("note")
            )
            for exception in check["exceptions"]
            for season in exception["seasons"]
        },
        moved_matches=tuple(
            MovedMatch((moved["competition"], moved["season"]), _key(moved["home"]), _key(moved["away"]), moved["note"])
            for moved in check["movedMatches"]
        ),
    )


def _team(entry: Mapping[str, Any]) -> TeamKey:
    return entry["country"], entry["name"]


def _key(value: list[str]) -> TeamKey:
    country, name = value
    return country, name
