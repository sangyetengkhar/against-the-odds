"""Managers and grounds from a Wikidata snapshot, and what was known of them when (protected test database)."""

import os
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import wikidata_support as wd
from canonical_support import counts, cup_file, entry, league_file, needs_pinned_files, pinned_files, rows
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from wikidata_support import ARSENAL, CHELSEA, EVERTON, claim, person, snapshot

from app.canonical.availability import QueryMode
from app.canonical.coverage import season_coverage, write_coverage
from app.canonical.eligibility import GroundDoubt
from app.canonical.fixtures import current_season_fixtures
from app.canonical.import_openfootball import import_openfootball
from app.canonical.import_wikidata import import_wikidata
from app.canonical.ingestion import ImportResult, IngestionError
from app.canonical.managers import InCharge, ManagerAnswer, kickoff_moment, managers_as_of, season_managers
from app.canonical.reference import ALL_SEASONS
from app.canonical.venues import VenueBasis, season_venues, venue_as_of
from app.canonical.wikidata import (
    CAPACITY,
    COORDINATES,
    HEAD_COACH,
    HOME_VENUE,
    LOCATION,
    OFFICIAL_NAME,
    POINT_IN_TIME,
    Snapshot,
    load_snapshot,
)
from app.canonical.wikidata_review import Review, read_review
from app.db.engine import Database

pytestmark = pytest.mark.database

TEAMS = {
    "clubList": {"repository": "clubs", "revision": "a" * 40},
    "teams": [
        {
            "name": name,
            "country": "ENG",
            "spellings": [{"country": "ENG", "name": name, "method": "reviewed", "evidence": "test"}],
        }
        for name in wd.CLUBS.values()
    ],
}
MATCHES = (
    entry("2024-08-17", "Arsenal FC", "Chelsea FC", [1, 0]),
    entry("2024-11-02", "Everton FC", "Chelsea FC", [0, 1], round="Matchday 2"),
    entry("2025-02-01", "Chelsea FC", "Arsenal FC", [2, 2], round="Matchday 3"),
)
LEAGUE = ("premier-league", 2024)
RECONSTRUCTED = QueryMode.RECONSTRUCTED
# The complete import: one answer per team and match, and one per match.
MANAGERS = {InCharge.ONE: 22518, InCharge.NONE: 705, InCharge.SEVERAL: 1}
GROUNDS = {VenueBasis.MATCH: 5, VenueBasis.DATED: 2136, VenueBasis.SEASON_CHECK: 9319, VenueBasis.MOVED: 13,
           VenueBasis.UNKNOWN: 139}  # fmt: skip
# Known, but left out of forecasts and models. 2,816 grounds and 21,478 managers remain.
UNDATED, ORIGIN = GroundDoubt.UNDATED, GroundDoubt.ORIGIN
GROUNDS_LEFT_OUT = {(UNDATED,): 5579, (UNDATED, ORIGIN): 2504, (ORIGIN,): 561}
MANAGERS_LEFT_OUT = 1040

FINAL = """= UEFA Champions League 2024/25

\u25aa Final
  Sat May 31 2025
    21:00  Arsenal FC (ENG)  v Chelsea FC (ENG)  2-0 (1-0)
"""

SMITH = claim("s1", "Q100", "2023-07-01", "2024-10-31")
JONES = claim("j1", "Q101", "2024-11-01")
COACHES: Mapping[str, Sequence[Mapping[str, Any]]] = {CHELSEA: [SMITH, JONES]}
PEOPLE = {"Q100": person("Ann Smith"), "Q101": person("Bo Jones")}


@pytest.fixture
def league(reference: Database) -> Database:
    import_openfootball(reference, [league_file(*MATCHES)], apply=True, teams=TEAMS)
    return reference


def load(database: Database, data: Snapshot, review: Review | None = None, *, apply: bool = True) -> ImportResult:
    return import_wikidata(database, data, review or wd.review(), apply=apply)


def at(year: int, month: int, day: int, hour: int = 12) -> datetime:
    return datetime(year, month, day, hour, tzinfo=UTC)


def in_charge(
    database: Database,
    moment: datetime,
    *,
    team: str = "Chelsea FC",
    mode: QueryMode = RECONSTRUCTED,
    known_at: datetime | None = None,
) -> ManagerAnswer:
    with database.connect() as connection:
        team_id = connection.execute(text("SELECT id FROM teams WHERE name = :name"), {"name": team}).scalar_one()
        return managers_as_of(connection, team_id, moment, mode, known_at=known_at)


def names(answer: ManagerAnswer) -> tuple[str, list[str]]:
    return answer.status.value, [spell.name for spell in answer.spells]


# ---- the import ----


def test_a_dry_run_writes_nothing_and_a_repeat_changes_nothing(league: Database) -> None:
    before = counts(league)
    dry = load(league, snapshot(COACHES, PEOPLE), apply=False)
    assert counts(league) == before
    assert dry.inserted > 0

    load(league, snapshot(COACHES, PEOPLE))
    stored = counts(league)
    assert (stored["managers"], stored["appointments"], stored["appointment_versions"]) == (2, 2, 2)
    assert (stored["venues"], stored["team_venues"], stored["home_ground_checks"]) == (3, 3, 3)
    again = load(league, snapshot(COACHES, PEOPLE))
    assert (again.inserted, again.updated) == (0, 0)
    assert counts(league) == stored | {"ingestion_runs": stored["ingestion_runs"] + 1}


def test_every_version_names_the_page_and_the_revision_it_comes_from(league: Database) -> None:
    load(league, snapshot(COACHES, PEOPLE | {"Q100": person("Ann Smith", claim("p1", CHELSEA, "2023", "2024"))}))
    with league.connect() as connection:
        assert rows(
            connection,
            """SELECT v.statement_id, r.locator, r.revision, r.licence_name, v.stated_by, v.accepted
               FROM appointment_versions v JOIN source_revisions r ON r.id = v.source_revision_id ORDER BY 1""",
        ) == [
            ("j1", CHELSEA, "1", "CC0-1.0", "team", True),
            ("p1", "Q100", "1", "CC0-1.0", "person", False),  # the club's page has the more precise dates
            ("s1", CHELSEA, "1", "CC0-1.0", "team", True),
        ]


def test_people_and_grounds_with_the_same_name_are_never_merged(league: Database) -> None:
    people = {"Q100": person("Ann Smith"), "Q101": person("Ann Smith")}
    load(league, snapshot(COACHES, people))
    with league.connect() as connection:
        assert rows(connection, "SELECT count(*), count(DISTINCT name) FROM managers") == [(2, 1)]


def test_a_manager_can_return_and_can_move_between_teams(league: Database) -> None:
    coaches = {
        CHELSEA: [claim("a", "Q100", "2020-08-01", "2021-05-31"), claim("b", "Q100", "2024-01-01")],
        EVERTON: [claim("c", "Q100", "2021-07-01", "2023-06-30")],
    }
    load(league, snapshot(coaches, PEOPLE))
    assert counts(league)["managers"] == 1
    assert counts(league)["appointments"] == 3
    first, second = in_charge(league, at(2021, 1, 1)), in_charge(league, at(2024, 8, 1))
    assert first.spell is not None
    assert second.spell is not None
    assert first.spell.id != second.spell.id
    assert names(in_charge(league, at(2022, 8, 1), team="Everton FC")) == ("one", ["Ann Smith"])


def test_assistants_and_unreviewed_pages_of_people_are_left_out(league: Database) -> None:
    people = PEOPLE | {
        "Q102": person("Cy Assistant", claim("x1", CHELSEA, "2020-07-01", role=wd.ASSISTANT)),
        "Q103": person("Di Unknown", claim("x2", EVERTON, "2020-07-01")),
        "Q104": person("Ed Known", claim("x3", EVERTON, "2023-07-01", "2025-06-30")),
    }
    result = load(league, snapshot(COACHES, people), wd.review(accepted={"x3": "checked"}))
    with league.connect() as connection:
        assert rows(connection, "SELECT name FROM managers ORDER BY 1") == [
            ("Ann Smith",),
            ("Bo Jones",),
            ("Ed Known",),
        ]
    assert "statements left out: 1 only on the coach's page and not reviewed" in result.changes


def test_roles_are_only_what_the_source_says(league: Database) -> None:
    coaches = {
        CHELSEA: [
            claim("a", "Q100", "2024-07-01", "2024-08-31", role=wd.CARETAKER),
            claim("b", "Q101", "2024-09-01", "2024-10-31", role=wd.INTERIM),
            claim("c", "Q100", "2024-11-01"),
        ]
    }
    load(league, snapshot(coaches, PEOPLE))
    found = [in_charge(league, at(2024, month, 15)).spell for month in (8, 9, 12)]
    assert [spell and spell.own["role"] for spell in found] == ["caretaker", "interim", "not_stated"]
    assert {spell and spell.own["announced_on"] for spell in found} == {None}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"Q9": {"name": "Leeds United FC"}}, "differ: Leeds United FC"),
    ],
)
def test_the_review_must_name_exactly_our_teams(league: Database, change: dict[str, Any], message: str) -> None:
    review = wd.review()
    more = replace(review, teams={**review.teams, ("ENG", change["Q9"]["name"]): "Q9"})
    with pytest.raises(IngestionError, match=message):
        load(league, snapshot(COACHES, PEOPLE), more)
    assert counts(league)["managers"] == 0


def test_a_ground_no_statement_links_with_the_team_is_refused(league: Database) -> None:
    review = wd.review(teams={CHELSEA: {"grounds": ["Q14"]}})
    with pytest.raises(IngestionError, match="No statement links these teams with their ground: Chelsea FC"):
        load(league, snapshot(COACHES, PEOPLE), review)


# ---- who was in charge ----


def test_a_change_of_manager_is_seen_the_day_after_and_never_before(league: Database) -> None:
    load(league, snapshot(COACHES, PEOPLE))
    assert names(in_charge(league, at(2024, 10, 30))) == ("one", ["Ann Smith"])
    # His end (31 October) and her start (1 November) are known at the end of those days.
    assert names(in_charge(league, at(2024, 10, 31))) == ("one", ["Ann Smith"])
    assert names(in_charge(league, at(2024, 11, 1))) == ("none", [])
    assert names(in_charge(league, at(2024, 11, 2, 0))) == ("one", ["Bo Jones"])
    answer = in_charge(league, at(2024, 11, 11))
    assert answer.tenure(date(2024, 11, 11)) == 10


def test_an_end_that_came_later_is_not_shown_at_an_earlier_moment(league: Database) -> None:
    load(league, snapshot(COACHES, PEOPLE))
    then = in_charge(league, at(2024, 9, 1)).spell
    today = in_charge(league, at(2024, 9, 1), known_at=at(2026, 12, 31)).spell
    assert then is not None
    assert then.end is None
    assert today is not None
    assert today.end is not None
    assert today.end.latest == date(2024, 10, 31)


def test_a_date_known_only_to_the_month_or_year_leaves_doubt(league: Database) -> None:
    coaches = {CHELSEA: [claim("a", "Q100", "2023", "2024-10"), claim("b", "Q101", "2024-10")]}
    load(league, snapshot(coaches, PEOPLE))
    assert names(in_charge(league, at(2023, 6, 1))) == ("none", [])  # the year is known at its end, never early
    assert names(in_charge(league, at(2024, 3, 1))) == ("one", ["Ann Smith"])
    assert names(in_charge(league, at(2024, 10, 15), known_at=at(2026, 1, 1))) == (
        "uncertain", ["Ann Smith", "Bo Jones"],
    )  # fmt: skip
    answer = in_charge(league, at(2024, 11, 15))
    assert names(answer) == ("one", ["Bo Jones"])
    assert answer.tenure(date(2024, 11, 15)) is None  # the first day is not known


def test_an_end_stated_only_to_the_year_gives_way_to_a_successor(league: Database) -> None:
    coaches = {CHELSEA: [claim("a", "Q100", "2020-07-01", "2024"), claim("b", "Q101", "2024-11-01")]}
    load(league, snapshot(coaches, PEOPLE))
    assert names(in_charge(league, at(2024, 9, 1))) == ("one", ["Ann Smith"])
    assert names(in_charge(league, at(2024, 11, 15))) == ("one", ["Bo Jones"])


def test_a_spell_without_a_start_is_never_returned(league: Database) -> None:
    load(league, snapshot({CHELSEA: [claim("a", "Q100", None, "2024-10-31")]}, PEOPLE))
    with league.connect() as connection:
        assert rows(connection, "SELECT availability, available_at FROM appointment_versions") == [("unknown", None)]
    assert names(in_charge(league, at(2024, 9, 1))) == ("none", [])


def test_overlapping_spells_are_reported_not_resolved(league: Database) -> None:
    coaches = {
        CHELSEA: [claim("a", "Q100", "2023-07-01", "2024-12-31"), claim("b", "Q101", "2024-11-01", "2025-06-30")]
    }
    load(league, snapshot(coaches, PEOPLE))
    # On the day itself nobody knew when she would leave: the new one counts. Looking back, the two overlap.
    assert names(in_charge(league, at(2024, 12, 1))) == ("one", ["Bo Jones"])
    looking_back = in_charge(league, at(2024, 12, 1), known_at=at(2025, 2, 1))
    assert names(looking_back) == ("several", ["Ann Smith", "Bo Jones"])


def test_an_open_spell_counts_only_until_somebody_else_starts(league: Database) -> None:
    coaches = {CHELSEA: [claim("a", "Q100", "2023-07-01"), claim("b", "Q101", "2024-11-01", "2024-12-31")]}
    load(league, snapshot(coaches, PEOPLE))
    assert names(in_charge(league, at(2024, 9, 1))) == ("one", ["Ann Smith"])
    assert names(in_charge(league, at(2024, 12, 1))) == ("one", ["Bo Jones"])
    # Whether she came back, or never left, is not known.
    assert names(in_charge(league, at(2025, 2, 1))) == ("one", ["Ann Smith"])


def test_an_open_end_on_the_persons_own_page_proves_nothing(league: Database) -> None:
    people = PEOPLE | {"Q104": person("Ed Known", claim("x3", EVERTON, "2023-07-01"))}
    load(league, snapshot(COACHES, people), wd.review(accepted={"x3": "checked"}))
    assert names(in_charge(league, at(2024, 9, 1), team="Everton FC")) == ("uncertain", ["Ed Known"])


def test_an_unknown_end_leaves_doubt(league: Database) -> None:
    load(league, snapshot({CHELSEA: [claim("a", "Q100", "2023-07-01", "unknown")]}, PEOPLE))
    assert names(in_charge(league, at(2024, 9, 1))) == ("uncertain", ["Ann Smith"])


def test_strict_mode_does_not_use_reconstructed_dates(league: Database) -> None:
    load(league, snapshot(COACHES, PEOPLE))
    assert names(in_charge(league, at(2024, 9, 1), mode=QueryMode.STRICT)) == ("none", [])


# ---- later snapshots ----

LATER = wd.FIRST_SNAPSHOT + timedelta(days=30)
MOMENTS = [at(2023, 6, 1) + timedelta(days=7 * week) for week in range(180)]  # to November 2026


def answers(database: Database) -> list[tuple[str, list[str]]]:
    return [names(in_charge(database, moment)) for moment in MOMENTS]


@pytest.mark.parametrize(
    "statements",
    [
        pytest.param([SMITH, claim("j1", "Q101", "2024-11-20")], id="another start"),
        pytest.param([claim("s1", "Q100", "2023-07-01", "2024-09-30"), JONES], id="another end"),
        pytest.param([SMITH, claim("j1", "Q101", "2024-11-01", role=wd.INTERIM)], id="another role"),
        pytest.param([SMITH, JONES, claim("n1", "Q100", "2024-01-01", "2025-01-01")], id="a spell added late"),
        pytest.param([SMITH, claim("j1", "Q101", "2024-11-01", "2025-05-31")], id="an old end added late"),
    ],
)
def test_a_later_correction_changes_no_earlier_answer(league: Database, statements: list[dict[str, Any]]) -> None:
    load(league, snapshot(COACHES, PEOPLE))
    before = answers(league)
    result = load(league, snapshot({CHELSEA: statements}, PEOPLE, at=LATER, revision=2))
    assert result.inserted_by_table["appointment_versions"] == 1
    assert answers(league) == before
    # It counts once it was seen, and in strict mode too, because then it was observed.
    with league.connect() as connection:
        assert rows(
            connection, "SELECT availability, available_at FROM appointment_versions ORDER BY id DESC LIMIT 1"
        ) in ([("verified", LATER)], [("reconstructed", at(2024, 11, 2, 0))])
        late = "SELECT coalesce(greatest(available_at, end_available_at), available_at) FROM appointment_versions"
        assert rows(connection, f"{late} ORDER BY id DESC LIMIT 1") == [(LATER,)]


def test_what_happened_after_the_last_snapshot_is_news_from_its_own_day(league: Database) -> None:
    load(league, snapshot(COACHES, PEOPLE, at=at(2025, 12, 27)))
    before = answers(league)
    ended = [SMITH, claim("j1", "Q101", "2024-11-01", "2026-01-10"), claim("n1", "Q100", "2026-01-12")]
    load(league, snapshot({CHELSEA: ended}, PEOPLE, at=at(2026, 1, 26), revision=2))
    unchanged = sum(moment < at(2026, 1, 10) for moment in MOMENTS)
    assert answers(league)[:unchanged] == before[:unchanged]
    assert names(in_charge(league, at(2026, 1, 10))) == ("one", ["Bo Jones"])
    assert names(in_charge(league, at(2026, 1, 14))) == ("one", ["Ann Smith"])


def test_a_statement_that_is_gone_needs_a_decision_and_then_counts_only_until_seen(league: Database) -> None:
    load(league, snapshot(COACHES, PEOPLE))
    before = answers(league)
    without = snapshot({CHELSEA: [SMITH]}, PEOPLE, at=LATER, revision=2)
    with pytest.raises(IngestionError, match="gone need a decision: j1"):
        load(league, without)
    load(league, without, wd.review(refused={"j1": "Never appointed"}))
    assert answers(league) == before
    assert names(in_charge(league, LATER - timedelta(days=1))) == ("one", ["Bo Jones"])
    assert names(in_charge(league, LATER + timedelta(days=1))) == ("none", [])
    assert load(league, without, wd.review(refused={"j1": "Never appointed"})).inserted == 0


def test_an_older_snapshot_is_refused_after_a_newer_one(league: Database) -> None:
    load(league, snapshot(COACHES, PEOPLE, at=LATER))
    with pytest.raises(IngestionError, match="A newer snapshot"):
        load(league, snapshot(COACHES, PEOPLE))


# ---- seasons ----


def test_both_managers_of_every_match_as_known_at_kick_off(league: Database) -> None:
    load(
        league,
        snapshot({**COACHES, ARSENAL: [claim("a", "Q102", "2020-01-01")]}, PEOPLE | {"Q102": person("Flo Gray")}),
    )
    with league.connect() as connection:
        found = season_managers(connection, *LEAGUE, RECONSTRUCTED)
        assert [(names(one.home)[1], names(one.away)[1]) for one in found] == [
            (["Flo Gray"], ["Ann Smith"]),
            ([], ["Bo Jones"]),  # Everton has none in this snapshot
            (["Bo Jones"], ["Flo Gray"]),
        ]
        coverage = season_coverage(connection, *LEAGUE)
        assert coverage.managers == {InCharge.ONE: 5, InCharge.NONE: 1}
        assert coverage.venues == {VenueBasis.SEASON_CHECK: 3}
        lines: list[str] = []
        write_coverage(connection, lines.append)
    assert "  premier-league 2024 Everton FC: none 1, 2024-11-02 to 2024-11-02" in lines


# ---- grounds ----


def venues(database: Database, competition: str = "premier-league", mode: QueryMode = RECONSTRUCTED) -> list[Any]:
    with database.connect() as connection:
        labels = {row.id: row.name for row in connection.execute(text("SELECT id, name FROM venues"))}
        found = season_venues(connection, competition, 2024, mode)
    return [(one.basis.value, labels.get(one.venue_id or 0), one.neutral) for one in found.values()]


def test_an_undated_ground_counts_only_for_a_confirmed_season(league: Database) -> None:
    wrong = {"competition": "premier-league", "country": "ENG", "name": "Chelsea FC", "seasons": [2024]}
    load(
        league, snapshot(COACHES, PEOPLE), wd.review(exceptions=[wrong | {"result": "contradicted", "note": "Another"}])
    )
    assert venues(league) == [
        ("season_check", "Emirates Stadium", False),
        ("season_check", "Goodison Park", False),
        ("unknown", None, False),
    ]
    assert {basis for basis, _name, _neutral in venues(league, mode=QueryMode.STRICT)} == {"unknown"}
    # The ground is Wikidata's; that Wikipedia confirmed it is the basis. Wikidata itself gives no date.
    with league.connect() as connection:
        answers = list(season_venues(connection, *LEAGUE, RECONSTRUCTED).values())
        assert [(answer.sources, answer.dated) for answer in answers] == [(("wikidata",), False)] * 2 + [((), False)]


def test_a_move_during_the_season_follows_the_stated_dates(league: Database) -> None:
    home = [claim("h1", "Q12", "1990", "2024-12-31"), claim("h2", "Q14", "2025-01-01")]
    moved = wd.item("Chelsea FC", {HOME_VENUE: home, HEAD_COACH: [SMITH, JONES]})
    away = (*MATCHES, entry("2024-09-14", "Chelsea FC", "Everton FC", [0, 0], round="Matchday 4"))
    review = wd.review(
        teams={CHELSEA: {"grounds": ["Q12", "Q14"], "temporary": ["Q14"]}},
        exceptions=[
            {
                "competition": "premier-league",
                "country": "ENG",
                "name": "Chelsea FC",
                "seasons": [2024],
                "result": "partly",
            }
        ],
    )
    load(league, snapshot(COACHES, PEOPLE, items={CHELSEA: moved}), review)
    assert ("dated", "New Ground", False) in venues(league)
    assert len(away) == 4
    with league.connect() as connection:
        assert rows(connection, "SELECT use FROM team_venue_versions v JOIN team_venues t ON t.id = v.team_venue_id "
                    "JOIN venues n ON n.id = t.venue_id WHERE n.name = 'New Ground'") == [("temporary",)]  # fmt: skip


def test_two_teams_can_share_a_ground(league: Database) -> None:
    shared = wd.item("Everton FC", {HOME_VENUE: [claim("h1", "Q12")]})
    load(league, snapshot(COACHES, PEOPLE, items={EVERTON: shared}), wd.review(teams={EVERTON: {"grounds": ["Q12"]}}))
    assert [name for _basis, name, _neutral in venues(league)] == [
        "Emirates Stadium",
        "Stamford Bridge",
        "Stamford Bridge",
    ]
    assert counts(league)["venues"] == 2


def test_a_match_known_to_have_been_moved_has_no_ground(league: Database) -> None:
    moved = {
        "competition": "premier-league", "season": 2024, "home": ["ENG", "Everton FC"], "away": ["ENG", "Chelsea FC"],
        "note": "Elsewhere",
    }  # fmt: skip
    load(league, snapshot(COACHES, PEOPLE), wd.review(moved=[moved]))
    assert venues(league)[1] == ("moved", None, False)
    with league.connect() as connection:
        assert rows(connection, "SELECT kind, detail, resolved_at FROM data_issues") == [
            ("venue_unknown", "Elsewhere", None)
        ]


@pytest.mark.parametrize("place", ["Q14", "Q60"])
def test_a_final_is_at_a_neutral_ground_if_the_source_names_it(reference: Database, place: str) -> None:
    import_openfootball(reference, [cup_file(FINAL, 2024)], apply=True, teams=TEAMS)
    match = wd.item("Final", {LOCATION: [claim("f1", place)], POINT_IN_TIME: [claim("f2", wd.when("2025-05-31"))]})
    data = snapshot({}, items={"Q50": match, "Q60": wd.item("A City", {})})
    ground = "Q14" if place == "Q14" else None
    load(reference, data, wd.review(finals=[{"season": 2024, "item": "Q50", "ground": ground}]))
    expected = ("match", "New Ground", True) if ground else ("moved", None, False)
    assert venues(reference, "champions-league") == [expected]


def test_a_final_whose_ground_the_review_overlooks_is_refused(reference: Database) -> None:
    import_openfootball(reference, [cup_file(FINAL, 2024)], apply=True, teams=TEAMS)
    match = wd.item("Final", {LOCATION: [claim("f1", "Q14")], POINT_IN_TIME: [claim("f2", wd.when("2025-05-31"))]})
    with pytest.raises(IngestionError, match="Q50 names a ground"):
        load(
            reference,
            snapshot({}, items={"Q50": match}),
            wd.review(finals=[{"season": 2024, "item": "Q50", "ground": None}]),
        )


def test_a_capacity_the_review_refuses_is_left_out(league: Database) -> None:
    load(league, snapshot(COACHES, PEOPLE), wd.review(refused={"Q12$2021": "Wrong"}))
    with league.connect() as connection:
        found = rows(connection, "SELECT statement_id FROM venue_capacities WHERE statement_id LIKE 'Q12%'")
    assert found == [("Q12$now",)]


def test_names_and_capacities_without_dates_are_not_history(league: Database) -> None:
    stadium = wd.item(
        "New Name",
        {
            OFFICIAL_NAME: [
                claim("n1", {"text": "Old Name", "language": "en"}, "1990", "2024-10-01"),
                claim("n2", {"text": "New Name", "language": "en"}, "2024-10-01"),
            ],
            CAPACITY: [claim("c1", 60000.0), claim("c2", 59000.0, on="2021")],
            COORDINATES: [claim("c3", {"latitude": 51.5, "longitude": -0.1})],
        },
    )
    load(league, snapshot(COACHES, PEOPLE, items={"Q12": stadium}))
    with league.connect() as connection:
        ground = connection.execute(text("SELECT id FROM venues WHERE name = 'New Name'")).scalar_one()
        early, middle, late = (
            venue_as_of(connection, ground, moment, RECONSTRUCTED)
            for moment in (at(2020, 9, 1), at(2024, 9, 1), at(2024, 11, 1))
        )
    assert (early.name, early.capacity) == ("Old Name", None)
    assert (middle.name, middle.capacity, middle.latitude) == ("Old Name", 59000, 51.5)
    assert (late.name, late.name_is_historical, late.capacity) == ("New Name", True, 59000)


# ---- the complete import ----


@needs_pinned_files
@pytest.mark.skipif("WIKIDATA_SNAPSHOT" not in os.environ, reason="needs the pinned snapshot (WIKIDATA_SNAPSHOT)")
def test_the_complete_import_and_that_no_match_sees_the_future(reference: Database) -> None:
    files, supplements = pinned_files()
    import_openfootball(reference, files, supplements=supplements, apply=True)
    review = read_review()
    data = load_snapshot(Path(os.environ["WIKIDATA_SNAPSHOT"]), review.snapshot_sha256)
    load(reference, data, review)
    again = load(reference, data, review)
    assert (again.inserted, again.updated) == (0, 0)
    with reference.transaction() as connection:
        connection.execute(text("ANALYZE"))  # as autovacuum does soon after a real import

    def seasons(until: datetime | None = None) -> list[Any]:
        """Every answer, as known at kick-off, for the matches until a moment."""
        found: list[Any] = []
        with reference.connect() as connection:
            for season in ALL_SEASONS:
                key = (season.competition, season.start_year)
                early = {
                    fixture["fixture_id"]
                    for fixture in current_season_fixtures(connection, *key)
                    if until is None or kickoff_moment(fixture["kickoff_at"], fixture["kickoff_date"]) <= until
                }
                found += [
                    (one.fixture_id, *(names(answer) for answer in (one.home, one.away)))
                    for one in season_managers(connection, *key, RECONSTRUCTED)
                    if one.fixture_id in early
                ]
                found += [one for one in season_venues(connection, *key, RECONSTRUCTED).items() if one[0] in early]
        return found

    with reference.connect() as connection:
        coverage = [season_coverage(connection, season.competition, season.start_year) for season in ALL_SEASONS]
    assert sum((season.managers for season in coverage), Counter[InCharge]()) == MANAGERS
    assert sum((season.venues for season in coverage), Counter[VenueBasis]()) == GROUNDS
    left_out = sum((season.grounds_left_out for season in coverage), Counter[tuple[GroundDoubt, ...]]())
    assert (left_out, sum(season.managers_left_out for season in coverage)) == (GROUNDS_LEFT_OUT, MANAGERS_LEFT_OUT)

    moment = at(2023, 2, 15)
    before = seasons(moment)
    # Everything that became known later: appointments and grounds that did not exist yet, and ends moved elsewhere.
    with reference.transaction() as connection:
        for table in ("appointment_versions", "team_venue_versions"):
            connection.execute(text(f"DELETE FROM {table} WHERE available_at > :moment"), {"moment": moment})  # noqa: S608
            moved = connection.execute(
                text(f"""
                    UPDATE {table} SET end_earliest = end_earliest + 400, end_latest = end_latest + 400,
                      end_available_at = end_available_at + INTERVAL '400 days'
                    WHERE end_available_at > :moment
                """),  # noqa: S608 - constants
                {"moment": moment},
            )
            assert moved.rowcount > 0
    assert len(before) > 10_000
    assert seasons(moment) == before
    assert seasons() != before


# ---- the database's own rules ----


@pytest.fixture
def loaded(league: Database) -> Database:
    load(league, snapshot(COACHES, PEOPLE))
    return league


@pytest.mark.parametrize(
    ("statement", "constraint"),
    [
        ("UPDATE appointment_versions SET role = 'boss'", "appointment_versions_role_check"),
        ("UPDATE appointment_versions SET start_latest = NULL", "appointment_versions_dates_check"),
        ("UPDATE appointment_versions SET start_earliest = '2030-01-01'", "appointment_versions_dates_check"),
        ("UPDATE appointment_versions SET end_state = 'dated', end_earliest = NULL, end_latest = NULL",
         "appointment_versions_end_check"),
        ("UPDATE appointment_versions SET availability = 'unknown'", "appointment_versions_available_at_check"),
        ("UPDATE venue_details SET latitude = 91", "venue_details_position_check"),
        ("UPDATE venue_capacities SET capacity = 0", "venue_capacities_capacity_check"),
        ("UPDATE home_ground_checks SET venue_id = NULL", "home_ground_checks_venue_check"),
        ("UPDATE team_venue_versions SET use = 'training'", "team_venue_versions_use_check"),
        ("INSERT INTO manager_external_ids (source_id, external_id, manager_id) "
         "SELECT source_id, external_id, manager_id FROM manager_external_ids", "manager_external_ids_pkey"),
    ],
)  # fmt: skip
def test_the_database_refuses_contradictory_rows(loaded: Database, statement: str, constraint: str) -> None:
    with pytest.raises(IntegrityError) as caught, loaded.transaction() as connection:
        connection.execute(text(statement))
    assert caught.value.orig.diag.constraint_name == constraint  # type: ignore[union-attr]
