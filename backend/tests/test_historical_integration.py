"""The application and the historical data together: identities, the read service, and that the existing
endpoints, predictions and forecasts do not notice any of it.

The API contract is compared with the historical data loaded in test_api_contract.py.
"""

import ast
import os
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from api_support import START_MS, RecordingTransport, api_settings, load_contract_seed
from canonical_support import entry, league_file, needs_pinned_files, pinned_files, rows
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

import app as application
from app.auth.repository import create_user
from app.auth.tokens import TokenService
from app.canonical.availability import Availability, QueryMode
from app.canonical.eligibility import Condition
from app.canonical.history import Reason, Sufficiency
from app.canonical.import_openfootball import import_openfootball
from app.canonical.load_decisions import load_decisions
from app.canonical.sources import SourcePermissionError
from app.canonical.standings import TableStatus
from app.canonical.wikidata import load_snapshot
from app.canonical.wikidata_review import read_review
from app.db.engine import Database
from app.historical.identity import (
    Authority,
    MatchStatus,
    ReviewedTeams,
    ReviewError,
    TeamStatus,
    match_identities,
    parse_reviewed_teams,
    read_reviewed_teams,
    team_identities,
)
from app.historical.report import write_report
from app.historical.service import (
    HistoricalData,
    HistoryState,
    HistoryUnavailableError,
    NotInHistoryError,
    _state,
)
from app.main import create_app

STRICT, RECONSTRUCTED = QueryMode.STRICT, QueryMode.RECONSTRUCTED
LEAGUE = ("premier-league", 2024)
PROVIDER = "football-data"
ARSENAL, CHELSEA, EVERTON, FULHAM = "Arsenal", "Chelsea", "Everton", "Fulham"  # as the provider writes them
SEASON = (
    entry("2024-08-17", "Arsenal FC", "Chelsea FC", {"ht": [1, 0], "ft": [2, 1]}),
    entry("2024-09-14", "Chelsea FC", "Everton FC", [0, 0], round="Matchday 2"),
    entry("2024-10-05", "Everton FC", "Arsenal FC", {"ft": [0, 2]}, round="Matchday 3"),
    entry("2024-11-02", "Everton FC", "Chelsea FC", {}, round="Matchday 4"),  # no score
)


# ---- without a database ----


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    return found | {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}


def test_nothing_that_serves_requests_uses_the_historical_data() -> None:
    """Pages, predictions and forecasts keep their own data until a change is approved."""
    package = Path(str(application.__file__)).parent
    outside = [path for path in package.rglob("*.py") if path.relative_to(package).parts[0] not in ("canonical",)]
    users = {
        str(path.relative_to(package))
        for path in outside
        if path.parent.name != "historical"
        and any(name.startswith(("app.canonical", "app.historical")) for name in imported_modules(path))
    }
    assert users == {"api/lifespan.py"}  # creates the service, and no route asks for it
    routes = (package / "api" / "routes").glob("*.py")
    assert not [path.name for path in routes if ".history" in path.read_text(encoding="utf-8")]


def test_the_reviewed_teams() -> None:
    review = read_reviewed_teams()
    assert review.provider == PROVIDER
    assert len(review.linked) == len(set(review.linked.values())) == 18
    assert {name for _country, name in review.without_team} == {"Coventry City", "Hull City"}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"withoutTeam": [{"country": "ENG", "spelling": " Arsenal ", "reason": "x"}]}, "listed twice"),
        ({"provider": "somebody"}, "Unknown provider"),
    ],
)
def test_a_contradicting_review_is_refused(change: dict[str, Any], message: str) -> None:
    document = {
        "provider": PROVIDER,
        "teams": [{"country": "ENG", "spelling": ARSENAL, "team": "Arsenal FC"}],
        "withoutTeam": [],
    }
    assert parse_reviewed_teams(document).linked == {("ENG", ARSENAL): "Arsenal FC"}
    with pytest.raises(ReviewError, match=message):
        parse_reviewed_teams(document | change)


@pytest.mark.skipif("WIKIDATA_SNAPSHOT" not in os.environ, reason="needs the saved snapshot (WIKIDATA_SNAPSHOT)")
def test_every_reviewed_spelling_is_a_name_of_that_club_and_of_no_other_in_wikidata() -> None:
    review = read_review()
    items = load_snapshot(Path(os.environ["WIKIDATA_SNAPSHOT"]), review.snapshot_sha256).items
    clubs = {club: items[item] for club, item in review.teams.items()}
    for (country, spelling), name in read_reviewed_teams().linked.items():
        named = [
            club
            for (club_country, club), item in clubs.items()
            if club_country == country and spelling in (item.label, *item.aliases)
        ]
        assert named == [name]


# ---- identities ----


def save(
    connection: Connection,
    home: tuple[int, str],
    away: tuple[int, str],
    kickoff: str = "2024-08-17T14:00:00Z",
    *,
    provider: str = PROVIDER,
    league: int = 2021,
    season: int = 2024,
    status: str = "NS",
) -> int:
    """One of the application's own matches."""
    number = connection.execute(text("SELECT count(*) FROM matches")).scalar_one()
    query = text("""
        INSERT INTO matches (provider, external_match_id, league_id, competition, season, home_team_id, home_team,
          away_team_id, away_team, kickoff_at, status)
        VALUES (:provider, :number, :league, 'x', :season, :home_id, :home, :away_id, :away, :kickoff, :status)
        RETURNING id
    """)
    values = {"home_id": home[0], "home": home[1], "away_id": away[0], "away": away[1], "kickoff": kickoff}
    more = {"provider": provider, "number": 990_000 + number, "league": league, "season": season, "status": status}
    return int(connection.execute(query, values | more).scalar_one())


def team(connection: Connection, name: str) -> int:
    return int(connection.execute(text("SELECT id FROM teams WHERE name = :name"), {"name": name}).scalar_one())


def empty_application_tables(database: Database) -> None:
    with database.transaction() as connection:
        for table in ("predictions", "matches", "users"):
            connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - constant


@pytest.fixture
def history(reference: Database) -> Iterator[Database]:
    empty_application_tables(reference)
    import_openfootball(reference, [league_file(*SEASON)], apply=True)
    yield reference
    empty_application_tables(reference)


@pytest.mark.database
def test_the_teams_of_the_saved_matches(history: Database) -> None:
    with history.connect() as connection:  # rolled back
        save(connection, (57, ARSENAL), (1076, "Coventry City"), season=2026)
        save(connection, (322, "Hull City"), (900, "Arsenal Reserves"), season=2026)
        save(connection, (62, EVERTON), (901, "Leicester City FC"), season=2026)  # a source's own spelling
        save(connection, (1, ARSENAL), (2, CHELSEA), provider="fixtures")
        found = team_identities(connection, PROVIDER)
        assert {external: (one.status, one.reviewed) for external, one in found.items()} == {
            57: (TeamStatus.LINKED, True),
            62: (TeamStatus.LINKED, True),
            322: (TeamStatus.WITHOUT_TEAM, True),
            900: (TeamStatus.NOT_REVIEWED, False),
            901: (TeamStatus.LINKED, False),
            1076: (TeamStatus.WITHOUT_TEAM, True),
        }
        assert found[57].team_id == team(connection, "Arsenal FC")
        assert found[1076].team_id is None
        # Fictional teams have the names of real clubs, and are none of them.
        assert team_identities(connection, "fixtures") == team_identities(connection, "api-football") == {}


@pytest.mark.database
def test_a_club_keeps_its_identity_in_every_competition(history: Database) -> None:
    with history.connect() as connection:
        save(connection, (57, "Arsenal FC"), (78, "Club Atl\u00e9tico de Madrid"), league=2001)
        found = team_identities(connection, PROVIDER)
        assert found[57].status is found[78].status is TeamStatus.NOT_REVIEWED  # a cup says no country
        save(connection, (57, ARSENAL), (61, CHELSEA), season=2026)
        found = team_identities(connection, PROVIDER)
        assert (found[57].status, found[57].names) == (TeamStatus.LINKED, (ARSENAL, "Arsenal FC"))
        assert found[78].status is TeamStatus.NOT_REVIEWED


@pytest.mark.database
def test_contradicting_evidence_links_nobody(history: Database) -> None:
    with history.connect() as connection:
        save(connection, (57, ARSENAL), (61, CHELSEA))
        save(connection, (57, EVERTON), (61, CHELSEA))  # one id, two clubs
        save(connection, (63, FULHAM), (64, "Fulham FC"))  # two ids, one club
        found = team_identities(connection, PROVIDER)
        assert {external: one.status for external, one in found.items()} == {
            57: TeamStatus.AMBIGUOUS,
            61: TeamStatus.LINKED,
            63: TeamStatus.AMBIGUOUS,
            64: TeamStatus.AMBIGUOUS,
        }
        assert found[57].team_id is found[63].team_id is found[64].team_id is None
        # A review that says "no such team" is out of date once the club has been imported.
        review = ReviewedTeams(PROVIDER, {}, {("ENG", "Chelsea FC"): "not imported"})
        save(connection, (99, "Chelsea FC"), (57, ARSENAL))
        assert team_identities(connection, PROVIDER, reviewed=review)[99].status is TeamStatus.AMBIGUOUS


@pytest.mark.database
def test_the_same_name_in_another_country_is_another_club(history: Database) -> None:
    with history.connect() as connection:
        name = "Real Sociedad"
        connection.execute(text("DELETE FROM team_names WHERE name = :name"), {"name": name})
        connection.execute(
            text("""
                INSERT INTO team_names (team_id, source_id, country_code, name, method)
                SELECT t.id, (SELECT min(id) FROM data_sources), 'ESP', :name, 'reviewed' FROM teams t
                WHERE t.name = :name
            """),
            {"name": name},
        )
        save(connection, (92, name), (61, CHELSEA))  # in the English league
        assert team_identities(connection, PROVIDER)[92].status is TeamStatus.NOT_REVIEWED


@pytest.mark.database
def test_a_review_that_names_an_unknown_team_is_refused(history: Database) -> None:
    review = ReviewedTeams(PROVIDER, {("ENG", ARSENAL): "Arsenal Ladies"}, {})
    with history.connect() as connection, pytest.raises(ReviewError, match="Arsenal Ladies"):
        team_identities(connection, PROVIDER, reviewed=review)


@pytest.mark.database
def test_which_saved_matches_have_a_fixture(history: Database) -> None:
    arsenal, chelsea, everton, fulham = (57, ARSENAL), (61, CHELSEA), (62, EVERTON), (63, FULHAM)
    with history.connect() as connection:
        expected = {
            save(connection, arsenal, chelsea): (MatchStatus.LINKED, True),
            save(connection, chelsea, everton, "2024-09-14T16:30:00Z"): (MatchStatus.LINKED, False),
            save(connection, chelsea, arsenal): (MatchStatus.NO_FIXTURE, None),  # the return match is another match
            save(connection, fulham, (1076, "Coventry City")): (MatchStatus.TEAM_NOT_LINKED, None),
            save(connection, arsenal, chelsea, season=2026): (MatchStatus.SEASON_NOT_IMPORTED, None),
            save(connection, arsenal, chelsea, league=9999): (MatchStatus.COMPETITION_NOT_IMPORTED, None),
            save(connection, arsenal, chelsea, provider="fixtures"): (MatchStatus.PROVIDER_NOT_LINKED, None),
            save(connection, arsenal, chelsea, provider="api-football", league=39): (
                MatchStatus.PROVIDER_NOT_LINKED,
                None,
            ),
        }
        before = rows(connection, "SELECT m::text FROM matches m ORDER BY id")
        found = match_identities(connection)
        assert {one.match_id: (one.status, one.same_kickoff) for one in found} == expected
        for one in found:
            assert (one.fixture_id is not None) == (one.status is MatchStatus.LINKED)
            assert one.authority is (Authority.CANONICAL if one.fixture_id else Authority.SAVED_MATCH)
            assert match_identities(connection, one.match_id) == [one]
        assert match_identities(connection, 2_000_000_000) == []
        lines: list[str] = []
        assert write_report(connection, lines.append) == 0
        assert "saved matches: 8, 2 have a canonical fixture" in lines
        assert "  without_team: Coventry City" in lines
        assert rows(connection, "SELECT m::text FROM matches m ORDER BY id") == before
        # Two fixtures fit: no link, because choosing one would be a guess.
        connection.execute(
            text("""
                INSERT INTO fixtures (season_id, stage_id, home_team_id, away_team_id, occurrence)
                SELECT season_id, stage_id, home_team_id, away_team_id, 2 FROM fixtures ORDER BY id LIMIT 1
            """)
        )
        assert match_identities(connection, found[0].match_id)[0].status is MatchStatus.SEVERAL_FIXTURES
        save(connection, (900, "Arsenal Reserves"), chelsea)
        assert write_report(connection, lines.append) == 1  # somebody has to look at it


# ---- the read service ----


@pytest.mark.database
def test_the_service_says_what_there_is(database: Database, history: Database) -> None:
    data = HistoricalData(history)
    assert data.state() is HistoryState.AVAILABLE
    with history.connect() as connection:  # rolled back
        connection.execute(text("DROP TABLE fixtures CASCADE"))
        assert _state(connection) is HistoryState.NOT_INSTALLED
    with history.transaction() as connection:
        connection.execute(text("TRUNCATE fixtures CASCADE"))
    assert data.state() is HistoryState.EMPTY
    with pytest.raises(HistoryUnavailableError, match="empty"), data.read():
        pass


@pytest.mark.database
def test_reading_cannot_change_anything(history: Database) -> None:
    with (
        pytest.raises(DBAPIError, match="read-only transaction"),
        HistoricalData(history).read() as reader,
    ):
        reader._connection.execute(text("DELETE FROM fixtures"))


@pytest.mark.database
def test_a_season_as_known_today(history: Database) -> None:
    with HistoricalData(history).read() as reader:
        [season] = [one for one in reader.seasons() if one.matches]
        assert (season.competition, season.start_year, season.teams) == (*LEAGUE, 3)
        assert (season.matches, season.results) == (4, 3)  # incomplete, and it says so
        names = {one.id: one.name for one in reader.teams(*LEAGUE)}
        assert sorted(names.values()) == ["Arsenal FC", "Chelsea FC", "Everton FC"]
        fixtures = reader.fixtures(*LEAGUE)
        assert [one.score for one in fixtures] == [(2, 1), (0, 0), (0, 2), None]  # the missing one is not 0-0
        assert Condition.NO_RESULT in fixtures[3].conditions
        [table] = reader.standings(*LEAGUE)
        assert table.status is TableStatus.INCOMPLETE
        assert reader.ties(*LEAGUE) == {}
        assert reader.quality(*LEAGUE).matches == 4
        [source] = reader.sources(*LEAGUE)
        assert (source.source, source.licence, source.revisions) == ("openfootball", "CC0-1.0", 1)
        assert set(source.availability) <= set(Availability)
        assert len(reader.managers(*LEAGUE, RECONSTRUCTED)) == 4  # every match, known or not
        assert set(reader.grounds(*LEAGUE, RECONSTRUCTED)) == {one.id for one in fixtures}
        for ask in (reader.teams, reader.fixtures, reader.standings, reader.quality, reader.sources):
            with pytest.raises(NotInHistoryError):
                ask("premier-league", 2025)


@pytest.mark.database
def test_a_source_that_may_not_be_shown_is_refused(history: Database) -> None:
    with history.transaction() as connection:
        connection.execute(
            text("""
                UPDATE source_permissions SET decision = 'denied' WHERE operation = 'display'
                AND source_id = (SELECT id FROM data_sources WHERE key = 'openfootball')
            """)
        )
    with HistoricalData(history).read() as reader, pytest.raises(SourcePermissionError):
        reader.fixtures(*LEAGUE)


@pytest.mark.database
def test_what_was_known_before_a_saved_match(history: Database) -> None:
    with history.transaction() as connection:
        current = save(connection, (57, ARSENAL), (61, CHELSEA), "2026-08-21T19:00:00Z", season=2026)
        promoted = save(connection, (1076, "Coventry City"), (57, ARSENAL), "2026-08-29T14:00:00Z", season=2026)
        linked = save(connection, (61, CHELSEA), (62, EVERTON), "2024-09-14T14:00:00Z")
        fictional = save(connection, (1, ARSENAL), (2, CHELSEA), "2026-08-21T19:00:00Z", provider="fixtures")
    with HistoricalData(history).read() as reader:
        found = reader.before_saved_match(current, RECONSTRUCTED)
        assert found.identity.authority is Authority.SAVED_MATCH  # no fixture, and its teams have a history
        assert found.data_until == date(2024, 11, 2)  # the two years after it are missing, and the caller can see it
        assert found.home_matches is not None
        assert found.away_matches is not None
        assert found.meetings is not None
        assert [match.regular_time for match in found.home_matches.value or ()] == [(0, 2), (2, 1)]  # newest first
        # Everton v Chelsea has no score: it is there, without one.
        assert [match.regular_time for match in found.away_matches.value or ()] == [None, (0, 0), (2, 1)]
        assert [match.regular_time for match in found.meetings.value or ()] == [(2, 1)]
        assert found.home_manager is not None
        assert found.home_manager.value is None  # not imported: no name

        # Strict: imported later, so nothing is verified, and it does not fall back.
        strict = reader.before_saved_match(current, STRICT)
        assert strict.home_matches is not None
        assert (strict.home_matches.status, strict.home_matches.value) == (Sufficiency.INSUFFICIENT, None)
        assert strict.home_matches.reasons == (Reason.NO_FACTS,)

        # A club without a team has no history, which is not the same as no matches.
        found = reader.before_saved_match(promoted, RECONSTRUCTED)
        assert (found.home_matches, found.home_manager, found.meetings) == (None, None, None)
        assert found.away_matches is not None

        # A match with a fixture never sees itself or what followed.
        found = reader.before_saved_match(linked, RECONSTRUCTED)
        assert found.identity.authority is Authority.CANONICAL
        assert found.data_until == date(2024, 8, 17)
        assert found.home_matches is not None
        assert found.away_matches is not None
        assert [match.regular_time for match in found.home_matches.value or ()] == [(2, 1)]
        assert not found.away_matches.value

        found = reader.before_saved_match(fictional, RECONSTRUCTED)
        assert (found.identity.home, found.home_matches, found.away_matches) == (None, None, None)
        with pytest.raises(NotInHistoryError):
            reader.before_saved_match(2_000_000_000, RECONSTRUCTED)


@pytest.mark.database
def test_the_service_and_the_history_give_the_same_answer(history: Database) -> None:
    cutoff = datetime(2024, 10, 1, tzinfo=UTC)
    with HistoricalData(history).read() as reader:
        arsenal = next(one.id for one in reader.teams(*LEAGUE) if one.name == "Arsenal FC")
        known = reader.before(cutoff, RECONSTRUCTED).team_matches(arsenal)
        assert [match.regular_time for match in known.value or ()] == [(2, 1)]
        later = reader.before(cutoff + timedelta(days=30), RECONSTRUCTED).team_matches(arsenal)
        assert len(later.value or ()) == 2


# ---- the application does not notice ----

PATHS = ("/api/matches", "/api/matches?status=finished", "/api/matches?team=arsenal", "/api/provider")


@pytest.mark.database
def test_historical_matches_are_neither_listed_nor_predictable(reference: Database) -> None:
    empty_application_tables(reference)
    load_contract_seed(reference)
    user = create_user(reference, name="Reader", email="reader@example.test", password_hash="$2b$04$" + "x" * 53)
    settings = api_settings()
    assert settings.jwt_secret is not None
    tokens = TokenService(settings.jwt_secret.get_secret_value(), "7d", clock=lambda: START_MS)
    auth = {"Authorization": f"Bearer {tokens.sign(user['id'])}"}
    transport = RecordingTransport()
    app = create_app(settings, database=reference, http_client=transport.client(), clock=lambda: START_MS)

    def own_rows(connection: Connection) -> list[Any]:
        return [rows(connection, f"SELECT t::text FROM {name} t ORDER BY id") for name in ("users", "matches")]  # noqa: S608 - constants

    with TestClient(app) as client:
        with reference.connect() as connection:
            before = own_rows(connection)
            own = [row[0] for row in rows(connection, "SELECT id FROM matches ORDER BY id")]
        paths = [*PATHS, *(f"/api/matches/{one}{more}" for one in own for more in ("", "/analysis"))]
        answers = [client.get(path) for path in paths]
        assert {answer.status_code for answer in answers} == {200}
        assert app.state.resources.history.state() is HistoryState.EMPTY

        import_openfootball(reference, [league_file(*SEASON)], apply=True)
        assert app.state.resources.history.state() is HistoryState.AVAILABLE
        assert [client.get(path).text for path in paths] == [answer.text for answer in answers]

        with reference.connect() as connection:
            fixtures = [row[0] for row in rows(connection, "SELECT id FROM fixtures")]
        historical = [one for one in fixtures if one not in own]
        assert len(historical) == len(fixtures)
        for fixture_id in historical:
            assert client.get(f"/api/matches/{fixture_id}").status_code == 404
            assert client.get(f"/api/matches/{fixture_id}/analysis").status_code == 404
            body = {"matchId": fixture_id, "predictedOutcome": "DRAW"}
            assert client.post("/api/predictions", json=body, headers=auth).status_code == 404
        with reference.connect() as connection:
            assert rows(connection, "SELECT count(*) FROM predictions") == [(0,)]
            assert own_rows(connection) == before
            # The database agrees: a prediction belongs to a saved match and to nothing else.
            assert rows(
                connection,
                """SELECT confrelid::regclass::text FROM pg_constraint
                   WHERE conrelid = 'predictions'::regclass AND contype = 'f' ORDER BY 1""",
            ) == [("matches",), ("users",)]
    assert transport.requests == []
    empty_application_tables(reference)


# ---- the complete import ----


@needs_pinned_files
@pytest.mark.database
def test_the_complete_history(reference: Database) -> None:
    files, supplements = pinned_files()
    import_openfootball(reference, files, supplements=supplements, apply=True)
    load_decisions(reference, apply=True)
    with reference.transaction() as connection:
        connection.execute(text("ANALYZE"))
    with HistoricalData(reference).read() as reader:
        seasons = reader.seasons()
        assert (len(seasons), sum(one.matches for one in seasons)) == (36, 11_612)
        disputed = Counter(
            (season.competition, season.start_year)
            for season in seasons
            for one in reader.fixtures(season.competition, season.start_year)
            if Condition.DISPUTED in one.conditions
        )
        assert disputed == {("champions-league", 2024): 2}
        # The play-off between Spezia and Verona is not in the data: two places stay open.
        [table] = reader.standings("serie-a", 2022)
        assert Counter(row.undecided_by for row in table.rows)["play_off"] == 2
        assert rows(reader._connection, "SELECT count(*) FROM data_issues WHERE kind = 'missing_match'") == [(1,)]
        assert sum(len(ties) for ties in reader.ties("champions-league", 2025).values()) == 23
        # Neither club played in any of them, which is why neither has a team.
        absent = "SELECT count(*) FROM team_names WHERE name ~ 'Coventry|Hull'"
        assert rows(reader._connection, absent) == [(0,)]
