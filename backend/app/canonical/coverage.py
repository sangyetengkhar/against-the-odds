"""How much of the history has a manager and a ground, and where the data is in doubt.

    uv run --locked python -m app.canonical.coverage

Development database only, in a READ ONLY transaction. Every match is asked twice, once per team for the
manager and once for the ground, as known at its kick-off (reconstructed mode).

A covered match is not a verified one: the source may be wrong. How a sample compares with other
publications is described in docs/football-data-validation.md.
"""

import argparse
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Final, TextIO

from sqlalchemy import Connection, text

from app.canonical.availability import QueryMode
from app.canonical.eligibility import USABLE_GROUND, GroundDoubt, ground_doubts, usable_evidence
from app.canonical.fixtures import current_season_fixtures
from app.canonical.managers import InCharge, season_managers
from app.canonical.venues import VenueBasis, season_venues
from app.config import Settings
from app.db.engine import open_application_database


@dataclass
class SeasonCoverage:
    competition: str
    start_year: int
    managers: Counter[InCharge] = field(default_factory=Counter)  # one per team and match
    venues: Counter[VenueBasis] = field(default_factory=Counter)  # one per match
    # (team id, status) -> the days of its matches without exactly one manager
    doubtful: defaultdict[tuple[int, InCharge], list[date]] = field(default_factory=lambda: defaultdict(list))
    without_ground: Counter[int] = field(default_factory=Counter)  # home team id -> matches

    # Known answers that eligibility.py leaves out of forecasts and models, and why.
    managers_left_out: int = 0
    grounds_left_out: Counter[tuple[GroundDoubt, ...]] = field(default_factory=Counter)

    @property
    def matches(self) -> int:
        return self.venues.total()


def season_coverage(connection: Connection, competition: str, start_year: int) -> SeasonCoverage:
    coverage = SeasonCoverage(competition, start_year)
    fixtures = {f["fixture_id"]: f for f in current_season_fixtures(connection, competition, start_year)}
    for managers in season_managers(connection, competition, start_year, QueryMode.RECONSTRUCTED):
        fixture = fixtures[managers.fixture_id]
        for side, answer in (("home_team_id", managers.home), ("away_team_id", managers.away)):
            coverage.managers[answer.status] += 1
            if answer.status is not InCharge.ONE:
                coverage.doubtful[fixture[side], answer.status].append(fixture["kickoff_date"])
            if answer.spell is not None and not usable_evidence(answer.spell.evidence):
                coverage.managers_left_out += 1
    for fixture_id, venue in season_venues(connection, competition, start_year, QueryMode.RECONSTRUCTED).items():
        coverage.venues[venue.basis] += 1
        if venue.venue_id is None:
            coverage.without_ground[fixtures[fixture_id]["home_team_id"]] += 1
        if venue.basis in USABLE_GROUND and (doubts := ground_doubts(venue)):
            coverage.grounds_left_out[doubts] += 1
    return coverage


_SEASONS: Final = text("""
    SELECT c.key AS competition, s.start_year FROM seasons s JOIN competitions c ON c.id = s.competition_id
    WHERE EXISTS (SELECT 1 FROM fixtures f WHERE f.season_id = s.id) ORDER BY c.id, s.start_year
""")
_COUNTS: Final = (
    (
        "appointments by role",
        "SELECT role, count(*) FROM appointment_versions WHERE accepted GROUP BY 1 ORDER BY 1",
    ),
    (
        "appointment start dates",
        """
        SELECT CASE WHEN start_earliest IS NULL THEN 'unknown' WHEN start_earliest = start_latest THEN 'day'
                    WHEN start_latest - start_earliest < 31 THEN 'month' ELSE 'year or longer' END, count(*)
        FROM appointment_versions WHERE accepted GROUP BY 1 ORDER BY 1
        """,
    ),
    (
        "appointment end dates",
        """
        SELECT CASE WHEN end_state <> 'dated' THEN end_state WHEN end_earliest = end_latest THEN 'day'
                    WHEN end_latest - end_earliest < 31 THEN 'month' ELSE 'year or longer' END, count(*)
        FROM appointment_versions WHERE accepted GROUP BY 1 ORDER BY 1
        """,
    ),
    (
        "appointment evidence",
        "SELECT evidence, count(*) FROM appointment_versions WHERE accepted GROUP BY 1 ORDER BY 1",
    ),
    (
        "appointments stated by",
        "SELECT stated_by, count(*) FROM appointment_versions WHERE accepted GROUP BY 1 ORDER BY 1",
    ),
    (
        "both pages state the spell",
        """
        SELECT CASE WHEN greatest(abs(a.start_earliest - b.start_latest), abs(a.start_latest - b.start_earliest)) <= 7
                      OR (a.start_earliest <= b.start_latest AND b.start_earliest <= a.start_latest)
                    THEN 'starts agree within 7 days' ELSE 'starts differ' END, count(*)
        FROM appointment_versions a JOIN appointment_versions b USING (appointment_id)
        WHERE a.accepted AND NOT b.accepted AND a.start_earliest IS NOT NULL AND b.start_earliest IS NOT NULL
        GROUP BY 1 ORDER BY 1
        """,
    ),
    (
        "ground statements",
        "SELECT use || ', ' || availability, count(*) FROM team_venue_versions WHERE accepted GROUP BY 1 ORDER BY 1",
    ),
    ("season checks of the ground", "SELECT result, count(*) FROM home_ground_checks GROUP BY 1 ORDER BY 1"),
    ("ground capacities", "SELECT availability, count(*) FROM venue_capacities GROUP BY 1 ORDER BY 1"),
    (
        "ground names",
        "SELECT kind || ', ' || availability, count(*) FROM venue_names GROUP BY 1 ORDER BY 1",
    ),
    ("ground evidence", "SELECT evidence, count(*) FROM team_venue_versions WHERE accepted GROUP BY 1 ORDER BY 1"),
    ("position evidence", "SELECT position_evidence, count(*) FROM venue_details GROUP BY 1 ORDER BY 1"),
    ("capacity evidence", "SELECT evidence, count(*) FROM venue_capacities GROUP BY 1 ORDER BY 1"),
    ("grounds without a position", "SELECT 'grounds', count(*) FROM venue_details WHERE latitude IS NULL"),
    (
        "same name, different items",
        """
        SELECT kind, count(*) FROM (
          SELECT 'managers' AS kind, name FROM managers GROUP BY name HAVING count(*) > 1
          UNION ALL SELECT 'grounds', name FROM venues GROUP BY name HAVING count(*) > 1
        ) doubles GROUP BY 1 ORDER BY 1
        """,
    ),
    (
        "managers",
        """
        SELECT 'with more than one team', count(*) FROM (
          SELECT manager_id FROM appointments GROUP BY 1 HAVING count(DISTINCT team_id) > 1) x
        UNION ALL
        SELECT 'who returned to a team', count(*) FROM (
          SELECT manager_id, team_id FROM appointments GROUP BY 1, 2 HAVING count(*) > 1) x
        """,
    ),
    (
        "grounds shared by several of our teams",
        "SELECT v.name, count(DISTINCT t.team_id) FROM team_venues t JOIN venues v ON v.id = t.venue_id "
        "GROUP BY v.id HAVING count(DISTINCT t.team_id) > 1 ORDER BY 1",
    ),
)  # fmt: skip


def write_coverage(connection: Connection, out: Callable[[str], None]) -> None:
    names = {row.id: row.name for row in connection.execute(text("SELECT id, name FROM teams"))}
    seasons = [
        season_coverage(connection, row.competition, row.start_year) for row in connection.execute(_SEASONS).all()
    ]
    out("managers as known at kick-off (one per team and match), and grounds (one per match)")
    for season in seasons:
        managers = ", ".join(f"{status.value} {season.managers[status]}" for status in InCharge)
        venues = ", ".join(f"{basis.value} {season.venues[basis]}" for basis in VenueBasis if season.venues[basis])
        share = 100 * season.managers[InCharge.ONE] / (season.managers.total() or 1)
        out(f"  {season.competition} {season.start_year}: {managers} ({share:.1f}% one); grounds: {venues}")
    all_managers = sum((season.managers for season in seasons), Counter[InCharge]())
    all_venues = sum((season.venues for season in seasons), Counter[VenueBasis]())
    out(f"  all: {', '.join(f'{status.value} {all_managers[status]}' for status in InCharge)}")
    out(f"  all grounds: {', '.join(f'{basis.value} {all_venues[basis]}' for basis in VenueBasis)}")
    without_check = all_venues[VenueBasis.MATCH] + all_venues[VenueBasis.DATED]
    out(f"  grounds that do not need a check by Wikipedia: {without_check}")

    out("teams without exactly one manager, by competition season (matches, first and last day)")
    for season in seasons:
        for (team, status), days in sorted(season.doubtful.items(), key=lambda one: (names[one[0][0]], one[0][1])):
            what = f"{status.value} {len(days)}, {min(days)} to {max(days)}"
            out(f"  {season.competition} {season.start_year} {names[team]}: {what}")
    out("teams with home matches at an unknown ground")
    for season in seasons:
        for team, count in sorted(season.without_ground.items(), key=lambda entry: names[entry[0]]):
            out(f"  {season.competition} {season.start_year} {names[team]}: {count}")
    for title, query in _COUNTS:
        counts = ", ".join(f"{name} {count}" for name, count in connection.execute(text(query))) or "none"
        out(f"{title}: {counts}")


def main(argv: Sequence[str] | None = None, *, settings: Settings | None = None, stdout: TextIO = sys.stdout) -> int:
    description = __doc__.split("\n")[0]
    argparse.ArgumentParser(prog="python -m app.canonical.coverage", description=description).parse_args(argv)
    current = settings or Settings()
    if current.app_env != "development":
        print("Refused: this command is only for APP_ENV=development.", file=stdout)
        return 1
    database = open_application_database(current)
    try:
        with database.connect() as connection:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            write_coverage(connection, lambda line: print(line, file=stdout, flush=True))
            return 0
    finally:
        database.dispose()


if __name__ == "__main__":
    sys.exit(main())
