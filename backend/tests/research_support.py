"""Small fictional seasons for the tests of the research package. The real teams' names are only used because the
import knows them; every score is invented."""

import random
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, timedelta
from itertools import permutations
from typing import Any
from unittest.mock import patch

import wikidata_support as wd
from canonical_support import cup_file, entry, league_file
from sqlalchemy import Connection, text
from wikidata_support import CHELSEA, claim, person, snapshot

from app.canonical.decisions import Decisions, Ruling
from app.canonical.import_openfootball import import_openfootball
from app.canonical.import_wikidata import import_wikidata
from app.canonical.load_decisions import load_decisions
from app.db.engine import Database
from research.dataset import read_only

ARSENAL, CHELSEA_FC, EVERTON, FULHAM = "Arsenal FC", "Chelsea FC", "Everton FC", "Fulham FC"
LEICESTER, SOUTHAMPTON = "Leicester City FC", "Southampton FC"
# One team leaves and another joins every season. Leicester returns after a year away.
SEASONS = {
    2020: (ARSENAL, CHELSEA_FC, EVERTON, LEICESTER),
    2021: (ARSENAL, CHELSEA_FC, EVERTON, FULHAM),
    2022: (ARSENAL, CHELSEA_FC, FULHAM, LEICESTER),
    2023: (ARSENAL, CHELSEA_FC, EVERTON, LEICESTER),
    2024: (ARSENAL, CHELSEA_FC, EVERTON, SOUTHAMPTON),
    2025: (ARSENAL, CHELSEA_FC, EVERTON, FULHAM),
}


def season(year: int, *, seed: int = 0, changes: dict[tuple[str, str], dict[str, Any]] | None = None) -> Any:
    """Four teams play each other twice, two matches at the same time every second week."""
    source, matches = random.Random(f"{year}/{seed}"), []  # noqa: S311 - fictional scores
    pairs = list(permutations(SEASONS[year], 2))
    source.shuffle(pairs)
    for number, (home, away) in enumerate(pairs):
        day = date(year, 9, 19) + timedelta(days=14 * (number // 2))
        score = {"ft": [source.randrange(4), source.randrange(3)]}
        values = {"round": f"Matchday {number // 2 + 1}", "score": score} | (changes or {}).get((home, away), {})
        matches.append(entry(day.isoformat(), home, away, **values))
    return league_file(*matches, year=year)


CUP = """\u25aa Round of 16
  Tue Feb 20 2024
    21:00  PSV (NED)  v Borussia Dortmund (GER)  1-1 (0-1)
    21:00  FC Porto (POR)  v Arsenal FC (ENG)  1-0 (0-0)
  Tue Mar 12
    21:00  Arsenal FC (ENG)  v FC Porto (POR)  4-2 pen. 1-0 a.e.t. (1-0, 1-0)
    21:00  Borussia Dortmund (GER)  v PSV (NED)  3-1 a.e.t. (1-1, 0-1)
"""
PAGE = "https://example.org/decision"

# The teams of these seasons, as the manager snapshot and the import need them: item -> name, and not English.
CLUBS = wd.CLUBS | {
    "Q4": FULHAM, "Q5": LEICESTER, "Q6": SOUTHAMPTON, "Q7": "PSV", "Q8": "Borussia Dortmund", "Q9": "FC Porto",
}  # fmt: skip
ABROAD = {"Q7": "NED", "Q8": "GER", "Q9": "POR"}
GROUNDS = wd.GROUNDS | {f"Q{number}": f"Ground {number}" for number in range(15, 20)}
TEAMS = {
    "clubList": {"repository": "clubs", "revision": "a" * 40},
    "teams": [
        {
            "name": name,
            "country": ABROAD.get(item, "ENG"),
            "spellings": [{"country": ABROAD.get(item, "ENG"), "name": name, "method": "reviewed", "evidence": "test"}],
        }
        for item, name in CLUBS.items()
    ],
}


def fill(database: Database, years: Sequence[int] = range(2020, 2025)) -> None:
    """The seasons with everything that makes the past difficult to read: a match without a time or a score, a
    disputed one, two rulings, a kick-off time stated for several matches, and a change of manager."""
    odd: dict[int, dict[tuple[str, str], dict[str, Any]]] = {
        2022: {(ARSENAL, FULHAM): {"score": None}, (FULHAM, LEICESTER): {"time": None}},
        2023: {(CHELSEA_FC, EVERTON): {"score": None}},
    }
    files = [season(year, changes=odd.get(year)) for year in years]
    if 2023 in years:
        files.append(cup_file(CUP, 2023))
    import_openfootball(database, files, apply=True, teams=TEAMS)
    if set(range(2020, 2025)) <= set(years):
        league, body = ("premier-league", 2023), ("League", "Test", PAGE)
        later, soon = date(2024, 3, 1), date(2024, 1, 20)
        rulings = (
            Ruling(*league, ("ENG", ARSENAL), ("ENG", EVERTON), "awarded", (3, 0), (1, 1), later, later, *body),
            Ruling(*league, ("ENG", CHELSEA_FC), ("ENG", EVERTON), "awarded", (0, 3), None, soon, soon, *body),
        )
        load_decisions(database, apply=True, decisions=Decisions(rulings=rulings))
        coaches = [claim("s1", "Q100", "2021-07-01", "2023-10-31"), claim("j1", "Q101", "2023-11-01")]
        people = {"Q100": person("Ann Smith"), "Q101": person("Bo Jones")}
        with patch.dict(wd.CLUBS, CLUBS), patch.dict(wd.GROUNDS, GROUNDS):
            review = wd.review(teams={item: {"country": country} for item, country in ABROAD.items()})
            [article] = {article for season, article in review.articles.items() if season[0] == "premier-league"}
            articles = {(name, year): article for name in ("premier-league", "champions-league") for year in years}
            review = replace(review, articles=articles)
            import_wikidata(database, snapshot({CHELSEA: coaches}, people), review, apply=True)
    with database.transaction() as connection:
        connection.execute(
            text("""
                INSERT INTO data_issues (season_id, fixture_id, source_revision_id, kind, detail)
                SELECT f.season_id, f.id, (SELECT min(id) FROM source_revisions), 'conflict', 'test'
                FROM fixtures f JOIN seasons s ON s.id = f.season_id
                WHERE s.start_year = 2021 ORDER BY f.id LIMIT 1
            """)
        )
        connection.execute(
            text("""
                UPDATE fixture_schedules SET kickoff_precision = 'time_carried'
                WHERE fixture_id IN (SELECT f.id FROM fixtures f JOIN stages s ON s.id = f.stage_id
                                     WHERE s.key = 'round-of-16')
            """)
        )


@contextmanager
def reading(database: Database) -> Iterator[Connection]:
    with read_only(database) as connection:
        yield connection
