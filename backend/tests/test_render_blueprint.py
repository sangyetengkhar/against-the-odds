"""render.yaml: the settings the production release depends on.

Read as text (no YAML dependency). The first release attempt (24 Dec 2026) failed on Render because
render.yaml set UV_PYTHON_PREFERENCE while Render's Python build sets UV_NO_MANAGED_PYTHON, which uv
refuses together. These checks keep that and the other release decisions from regressing.
"""

import re
from pathlib import Path
from typing import Final

import pytest

RENDER_YAML: Final = Path(__file__).resolve().parents[2] / "render.yaml"
_ENV_ENTRY: Final = re.compile(
    r"^\s*- key: (?P<key>\S+)(?:\s*#.*)?\n\s*(?P<field>value|sync): (?P<value>.+?)\s*(?:#.*)?$", re.MULTILINE
)


def _environment() -> dict[str, str]:
    """Key -> value text (quotes kept), or "sync: false" for dashboard-only values."""
    entries: dict[str, str] = {}
    for match in _ENV_ENTRY.finditer(RENDER_YAML.read_text(encoding="utf-8")):
        key = match["key"]
        assert key not in entries, f"{key} is listed twice"
        entries[key] = match["value"] if match["field"] == "value" else f"sync: {match['value']}"
    return entries


def _setting(name: str) -> str:
    match = re.search(rf"^    {name}: (.+)$", RENDER_YAML.read_text(encoding="utf-8"), re.M)
    assert match is not None, f"{name} is missing"
    return match[1].strip()


def test_uv_uses_renders_python_without_the_conflicting_preference_variable() -> None:
    environment = _environment()
    assert "UV_PYTHON_PREFERENCE" not in environment
    assert environment["UV_NO_MANAGED_PYTHON"] == '"1"'
    assert environment["PYTHON_VERSION"] == '"3.14.10"'
    assert environment["UV_VERSION"] == '"0.13.13"'


def test_the_service_builds_and_starts_as_the_release_was_rehearsed() -> None:
    text = RENDER_YAML.read_text(encoding="utf-8")
    assert _setting("runtime") == "python"
    assert _setting("rootDir") == "backend"
    assert _setting("buildCommand") == "uv sync --locked --no-dev"
    assert _setting("healthCheckPath") == "/api/health"
    assert _setting("autoDeployTrigger") == "commit"
    start = " ".join(text.split("startCommand: >-", 1)[1].split("healthCheckPath", 1)[0].split())
    assert start == (
        "uv run --no-sync uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1"
        " --no-server-header --no-access-log --no-proxy-headers"
    )


@pytest.mark.parametrize("key", ["DATABASE_URL", "JWT_SECRET", "CLIENT_ORIGIN", "FOOTBALL_DATA_ORG_TOKEN"])
def test_secrets_and_production_values_are_never_overwritten_by_a_sync(key: str) -> None:
    assert _environment()[key] == "sync: false"


def test_the_release_decisions_are_kept() -> None:
    environment = _environment()
    assert environment["APP_ENV"] == "production"
    assert environment["TRUSTED_PROXY_HOPS"] == '"3"'  # D5, measured on Render
    assert environment["FOOTBALL_SYNC_ENABLED"] == '"false"'  # D4
    # A generated JWT_SECRET would sign every user out.
    assert not re.search(r"^\s*generateValue:", RENDER_YAML.read_text(encoding="utf-8"), re.MULTILINE)
