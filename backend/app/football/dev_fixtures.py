"""DEVELOPMENT FIXTURES: NOT REAL FOOTBALL DATA (Python port).

Port of server/src/services/devFixtures.js and the fixtures provider in
server/src/services/providers/index.js, giving exactly the same seasons.

Used only when the fixtures provider is chosen explicitly. Every club is fictional, the
competition is labelled "Development League", and the frontend shows a banner whenever this
data is in use. Results come from a seeded random number generator (mulberry32), so they are
the same on every run. JavaScript's 32-bit integer arithmetic is reproduced with masks.
"""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Literal, TypedDict

from app.football.rate_limiter import RateLimitSnapshot
from app.js_compat import UINT32_MASK, date_time_ms, imul, to_iso_string, to_uint32

DEV_LEAGUE_ID: Final = 9999
DEV_LEAGUE_NAME: Final = "Development League (sample data)"

CLUBS: Final = (
    "Northbridge FC",
    "Ashford Rovers",
    "Kingsmere United",
    "Harbour City",
    "Redcliffe Athletic",
    "Westvale Town",
    "Ironmoor",
    "Saltmarsh Wanderers",
    "Elmhurst Albion",
    "Granite Park",
    "Lowfield Rangers",
    "Brackenridge",
    "Crown Valley",
    "Oakhaven",
    "Stormport",
    "Millbrook Vale",
    "Thornbury Forest",
    "Eastgate Celtic",
    "Riverside Harriers",
    "Copperhill",
)

# \Z, not $: JavaScript's $ (without the m flag) matches only at the very end of the string.
_CLUB_SUFFIX: Final = re.compile(r" (FC|United|Town|City|Athletic|Rovers)\Z")
_SATURDAY: Final = 5  # datetime.weekday(); JavaScript's getUTCDay() calls it 6
_TWO_HOURS_MS: Final = 2 * 60 * 60_000


class FixtureMatch(TypedDict):
    """A generated match, in the provider's internal shape (camelCase, as in JavaScript)."""

    externalMatchId: int
    leagueId: int
    season: int
    competition: str
    competitionLogo: None
    round: str
    venue: str
    homeTeamId: int
    homeTeam: str
    homeTeamLogo: None
    awayTeamId: int
    awayTeam: str
    awayTeamLogo: None
    kickoffAt: str
    status: Literal["FT", "NS"]
    homeScore: int | None
    awayScore: int | None


class ProviderMatch(FixtureMatch):
    provider: Literal["fixtures"]


class ActiveCompetition(TypedDict):
    leagueId: int
    code: str
    season: int


def seeded_random(seed: int) -> Callable[[], float]:
    """mulberry32: a deterministic pseudo-random generator returning floats in [0, 1)."""
    state = to_uint32(seed)

    def next_value() -> float:
        nonlocal state
        state = (state + 0x6D2B79F5) & UINT32_MASK
        x = imul(state ^ (state >> 15), 1 | state)
        x = ((x + imul(x ^ (x >> 7), 61 | x)) & UINT32_MASK) ^ x
        return ((x ^ (x >> 14)) & UINT32_MASK) / 4294967296

    return next_value


def poisson_sample(lam: float, random: Callable[[], float]) -> int:
    """Knuth's method: count uniform draws until their product falls to exp(-lam)."""
    limit = math.exp(-lam)
    k = 0
    p = 1.0
    while True:  # a do-while loop in JavaScript
        k += 1
        p *= random()
        if not p > limit:
            break
    return k - 1


def build_rounds(team_count: int) -> list[list[tuple[int, int]]]:
    """Double round-robin schedule (circle method): 38 rounds of 10 matches for 20 clubs."""
    ids = list(range(team_count))
    first_half: list[list[tuple[int, int]]] = []
    for round_index in range(team_count - 1):
        pairs: list[tuple[int, int]] = []
        i = 0
        while i < team_count / 2:
            a, b = ids[i], ids[team_count - 1 - i]
            pairs.append((a, b) if round_index % 2 == 0 else (b, a))
            i += 1
        first_half.append(pairs)
        ids.insert(1, ids.pop())  # rotate all but the first team
    second_half = [[(away, home) for home, away in pairs] for pairs in first_half]
    return first_half + second_half


def _season_start(season: int) -> datetime:
    """Date.UTC(season, 7, 15, 15, 0, 0), moved forward to a Saturday (the third of August)."""
    # Date.UTC reads years 0 to 99 as 1900 to 1999; the port keeps that quirk. A season runs
    # into the next year, and Python dates end at 9999, so the last season supported is 9998.
    year = 1900 + season if 0 <= season <= 99 else season
    if not 1 <= year <= 9998:
        raise ValueError("season must give a year from 1 to 9998")
    start = datetime(year, 8, 15, 15, tzinfo=UTC)
    while start.weekday() != _SATURDAY:
        start += timedelta(days=1)
    return start


def _kickoff(start: datetime, round_index: int, slot: int) -> datetime:
    day = start + timedelta(days=round_index * 7 + (1 if slot >= 8 else 0))  # two games on Sunday
    hour = 12 if slot % 4 == 0 else 14 if slot % 4 == 1 else 17
    return day.replace(hour=hour, minute=30 if slot % 2 else 0)


def generate_development_season(season: int, now: datetime | None = None) -> list[FixtureMatch]:
    """All 380 matches of a fictional season; those kicked off over 2 hours before `now` are finished."""
    random = seeded_random(season * 7919)
    strength = [0.75 + random() * 0.6 for _ in CLUBS]  # fixed hidden team strengths
    start = _season_start(season)
    now_ms = date_time_ms(now if now is not None else datetime.now(UTC))

    matches: list[FixtureMatch] = []
    for round_index, pairs in enumerate(build_rounds(len(CLUBS))):
        for slot, (home_index, away_index) in enumerate(pairs):
            kickoff = _kickoff(start, round_index, slot)
            home_goals = poisson_sample(1.45 * strength[home_index] / strength[away_index], random)
            away_goals = poisson_sample(1.15 * strength[away_index] / strength[home_index], random)
            played = date_time_ms(kickoff) + _TWO_HOURS_MS < now_ms
            matches.append(
                {
                    "externalMatchId": 900000 + round_index * 10 + slot,
                    "leagueId": DEV_LEAGUE_ID,
                    "season": season,
                    "competition": DEV_LEAGUE_NAME,
                    "competitionLogo": None,
                    "round": f"Matchday {round_index + 1}",
                    "venue": f"{_CLUB_SUFFIX.sub('', CLUBS[home_index], count=1)} Ground",
                    "homeTeamId": 9001 + home_index,
                    "homeTeam": CLUBS[home_index],
                    "homeTeamLogo": None,
                    "awayTeamId": 9001 + away_index,
                    "awayTeam": CLUBS[away_index],
                    "awayTeamLogo": None,
                    "kickoffAt": to_iso_string(kickoff),
                    "status": "FT" if played else "NS",
                    "homeScore": home_goals if played else None,
                    "awayScore": away_goals if played else None,
                }
            )
    return matches


@dataclass(frozen=True)
class FixturesProvider:
    """The "fixtures" provider: fictional, clearly labelled development data.

    In Express the season comes from the application settings; here it is passed in, so this
    module stays independent of configuration. Head-to-head comes from the generated season.
    """

    id: str = "fixtures"
    name: str = "Development sample data"
    url: None = None
    attribution: str = "Fictional development data \u2014 not real football results"
    fetch_head_to_head: None = None  # head-to-head comes from the generated season itself

    def is_configured(self) -> bool:
        return True

    def missing_config_message(self) -> str:
        return ""

    def active_competition(self, season: int) -> ActiveCompetition:
        return {"leagueId": DEV_LEAGUE_ID, "code": "DEV", "season": season}

    def fetch_season(self, season: int, now: datetime | None = None) -> list[ProviderMatch]:
        return [{**match, "provider": "fixtures"} for match in generate_development_season(season, now)]

    def quota(self) -> RateLimitSnapshot | None:
        return None  # fictional data is not rate limited


fixtures_provider: Final = FixturesProvider()
