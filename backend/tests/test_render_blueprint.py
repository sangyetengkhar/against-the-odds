"""render.yaml on the rollback branch: V1's Express Blueprint.

Read as text (no YAML dependency). This branch puts V1 back on Render (docs/release-checklist.md
section 9). On develop this file checks V2's Python Blueprint instead; here it checks that a sync
restores V1 exactly as it ran before the release, keeps every secret, and cannot regenerate the
JWT secret (which would sign every user out).
"""

import re
from pathlib import Path
from typing import Final

import pytest

REPOSITORY: Final = Path(__file__).resolve().parents[2]
RENDER_YAML: Final = REPOSITORY / "render.yaml"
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


def test_the_service_runs_v1_express_again() -> None:
    assert _setting("runtime") == "node"
    assert _setting("rootDir") == "server"
    assert _setting("buildCommand") == "npm ci && npm run db:init"
    assert _setting("startCommand") == "npm start"
    assert _setting("healthCheckPath") == "/api/health"
    assert (REPOSITORY / "server" / "src" / "server.js").is_file()


def test_v1s_node_settings_are_restored() -> None:
    environment = _environment()
    assert environment["NODE_ENV"] == "production"
    assert environment["NODE_VERSION"] == '"22"'
    assert "UV_PYTHON_PREFERENCE" not in environment


@pytest.mark.parametrize("key", ["DATABASE_URL", "JWT_SECRET", "CLIENT_ORIGIN", "FOOTBALL_DATA_ORG_TOKEN"])
def test_secrets_and_production_values_are_never_overwritten_by_a_sync(key: str) -> None:
    assert _environment()[key] == "sync: false"


def test_the_jwt_secret_is_never_regenerated() -> None:
    # v1.0.0's render.yaml generated the secret; a sync of a generated value could replace it.
    assert not re.search(r"^\s*generateValue:", RENDER_YAML.read_text(encoding="utf-8"), re.MULTILINE)
