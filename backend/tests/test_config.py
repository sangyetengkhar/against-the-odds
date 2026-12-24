"""Settings: defaults, environment parsing and secret handling (no database, no network)."""

import pytest
from pydantic import ValidationError

from app.config import Settings

FAKE_TOKEN = "Synthetic-Token-41b8"  # noqa: S105 - synthetic, never a real football-data.org token
FAKE_CREDENTIAL = "Synthetic-Cred-7f3a9c"

FOOTBALL_VARIABLES = (
    "FOOTBALL_PROVIDER",
    "FOOTBALL_COMPETITION",
    "FOOTBALL_COMPETITION_ID",
    "FOOTBALL_SEASON",
    "FOOTBALL_CACHE_TTL_MINUTES",
    "FOOTBALL_DATA_ORG_TOKEN",
    "FOOTBALL_DATA_ORG_BASE_URL",
    "FOOTBALL_DATA_ORG_REQUESTS_PER_MINUTE",
    "FOOTBALL_SYNC_ENABLED",
)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*FOOTBALL_VARIABLES, "APP_ENV", "DATABASE_URL", "TEST_DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)


def settings_from(monkeypatch: pytest.MonkeyPatch, **variables: str) -> Settings:
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    return Settings(_env_file=None)  # never the developer's backend/.env


def test_defaults_match_the_express_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings_from(monkeypatch)

    assert settings.app_env == "development"
    assert settings.database_url is None
    assert settings.test_database_url is None
    assert settings.football_provider == "football-data"
    assert settings.football_competition == "PL"
    assert settings.football_competition_id == 2021
    assert settings.football_season == 2026
    assert settings.football_cache_ttl_minutes == 60
    assert settings.football_data_org_token is None
    assert settings.football_data_org_base_url == "https://api.football-data.org/v4"
    assert settings.football_data_org_requests_per_minute == 10


def test_football_synchronisation_is_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    assert settings_from(monkeypatch).football_sync_enabled is False


@pytest.mark.parametrize(("value", "expected"), [("true", True), ("1", True), ("false", False), ("0", False)])
def test_synchronisation_is_enabled_only_explicitly(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: bool
) -> None:
    assert settings_from(monkeypatch, FOOTBALL_SYNC_ENABLED=value).football_sync_enabled is expected


def test_an_unclear_synchronisation_value_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        settings_from(monkeypatch, FOOTBALL_SYNC_ENABLED="sometimes")


@pytest.mark.parametrize(("value", "expected"), [(" Fixtures ", "fixtures"), ("FOOTBALL-DATA", "football-data")])
def test_the_provider_is_trimmed_and_lowercased_as_in_express(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: str
) -> None:
    assert settings_from(monkeypatch, FOOTBALL_PROVIDER=value).football_provider == expected


def test_api_football_is_refused_with_an_explanation(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError, match="API-Football adapter was omitted"):
        settings_from(monkeypatch, FOOTBALL_PROVIDER="api-football")


@pytest.mark.parametrize("value", ["  ", "football", "neon"])
def test_unknown_providers_are_refused(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    with pytest.raises(ValidationError):
        settings_from(monkeypatch, FOOTBALL_PROVIDER=value)


def test_the_competition_code_is_normalised_and_mapped_to_its_id(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings_from(monkeypatch, FOOTBALL_COMPETITION=" pl ")
    assert (settings.football_competition, settings.football_competition_id) == ("PL", 2021)


def test_an_explicit_competition_id_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings_from(monkeypatch, FOOTBALL_COMPETITION="ELC", FOOTBALL_COMPETITION_ID="2016")
    assert (settings.football_competition, settings.football_competition_id) == ("ELC", 2016)


def test_an_unknown_competition_needs_an_id_for_football_data(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError, match='Set FOOTBALL_COMPETITION_ID for competition "ELC"'):
        settings_from(monkeypatch, FOOTBALL_COMPETITION="ELC")


def test_fixtures_need_no_competition_id(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings_from(monkeypatch, FOOTBALL_PROVIDER="fixtures", FOOTBALL_COMPETITION="DEV")
    assert settings.football_competition_id is None


def test_empty_variables_mean_the_default_as_in_express(monkeypatch: pytest.MonkeyPatch) -> None:
    empty = dict.fromkeys(FOOTBALL_VARIABLES, "")
    settings = settings_from(monkeypatch, APP_ENV="", **empty)
    assert settings == Settings(_env_file=None, app_env="development")


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("FOOTBALL_SEASON", "0"),
        ("FOOTBALL_SEASON", "abc"),
        ("FOOTBALL_SEASON", "2026.5"),
        ("FOOTBALL_SEASON", "9999"),
        ("FOOTBALL_CACHE_TTL_MINUTES", "-5"),
        ("FOOTBALL_DATA_ORG_REQUESTS_PER_MINUTE", "0"),
        ("FOOTBALL_COMPETITION_ID", "0"),
    ],
)
def test_invalid_numbers_are_refused_instead_of_silently_replaced(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    # Express would quietly use the default here; a typo must not select another season.
    with pytest.raises(ValidationError):
        settings_from(monkeypatch, **{name: value})


def test_valid_numbers_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = settings_from(
        monkeypatch, FOOTBALL_SEASON="2025", FOOTBALL_CACHE_TTL_MINUTES="15", FOOTBALL_DATA_ORG_REQUESTS_PER_MINUTE="30"
    )
    assert (settings.football_season, settings.football_cache_ttl_minutes) == (2025, 15)
    assert settings.football_data_org_requests_per_minute == 30


def test_secrets_never_appear_in_representations(monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"postgresql://ato_dev:{FAKE_CREDENTIAL}@localhost:5433/against_the_odds"
    settings = settings_from(monkeypatch, FOOTBALL_DATA_ORG_TOKEN=FAKE_TOKEN, DATABASE_URL=url, TEST_DATABASE_URL=url)
    shown = repr(settings) + str(settings) + str(settings.model_dump())
    assert FAKE_TOKEN not in shown
    assert FAKE_CREDENTIAL not in shown
    assert settings.football_data_org_token is not None
    assert settings.football_data_org_token.get_secret_value() == FAKE_TOKEN


def test_validation_errors_never_echo_secret_values(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError) as caught:
        settings_from(monkeypatch, FOOTBALL_DATA_ORG_TOKEN=FAKE_TOKEN, FOOTBALL_SEASON="abc")
    assert FAKE_TOKEN not in str(caught.value)


def test_unrelated_variables_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    # Express-only settings such as the API-Football key are not read by this backend.
    settings = settings_from(monkeypatch, FOOTBALL_API_KEY=FAKE_TOKEN, JWT_SECRET=FAKE_TOKEN)
    assert FAKE_TOKEN not in str(settings.model_dump())
