"""The experiments (research/) and their libraries stay out of the running application."""

import ast
import subprocess
import sys
import tomllib
from pathlib import Path

BACKEND = Path(__file__).parents[1]
RESEARCH_ONLY = {"numpy", "scipy", "matplotlib"}  # each one was approved
BROUGHT_ALONG = {  # by Matplotlib
    "contourpy", "cycler", "fonttools", "kiwisolver", "packaging", "pillow", "pyparsing", "python-dateutil",
}  # fmt: skip
SHARED = {"tzdata"}  # psycopg asks for it on Windows, python-dateutil everywhere


def closure(lock: dict[str, dict[str, object]], roots: list[str]) -> set[str]:
    found: set[str] = set()
    while roots:
        name = roots.pop()
        if name not in found:
            found.add(name)
            package = lock[name]
            needed: list[dict[str, str]] = package.get("dependencies", [])  # type: ignore[assignment]
            extras: dict[str, list[dict[str, str]]] = package.get("optional-dependencies", {})  # type: ignore[assignment]
            roots += [one["name"] for one in [*needed, *(one for extra in extras.values() for one in extra)]]
    return found


def test_production_installs_none_of_the_research_libraries() -> None:
    project = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))
    lock = {
        package["name"]: package
        for package in tomllib.loads((BACKEND / "uv.lock").read_text(encoding="utf-8"))["package"]
    }
    groups = lock["against-the-odds-backend"]["dev-dependencies"]
    assert {one["name"] for one in groups["research"]} == RESEARCH_ONLY
    assert closure(lock, [one["name"] for one in groups["research"]]) == RESEARCH_ONLY | BROUGHT_ALONG | SHARED
    runtime = closure(lock, ["against-the-odds-backend"])
    assert "fastapi" in runtime
    assert not runtime & (RESEARCH_ONLY | BROUGHT_ALONG)
    assert not closure(lock, [one["name"] for one in groups["dev"]]) & RESEARCH_ONLY
    # Without this setting uv installs only `dev`, and production (--no-dev) not even that.
    assert "default-groups" not in project["tool"]["uv"]


def test_the_application_never_imports_the_experiments() -> None:
    for folder in ("app", "migrations"):
        for path in (BACKEND / folder).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
                names += [node.module or ""] if isinstance(node, ast.ImportFrom) else []
                assert not {name.split(".")[0] for name in names} & {*RESEARCH_ONLY, "research"}, path


def test_the_application_starts_without_the_research_libraries() -> None:
    """Every module of the application, in a new process where importing them fails."""
    script = f"""
import importlib, pkgutil, sys
for name in {sorted([*RESEARCH_ONLY, "research"])!r}:
    sys.modules[name] = None
import app, app.main
for module in pkgutil.walk_packages(app.__path__, "app."):
    importlib.import_module(module.name)
app.main.create_app()
"""
    done = subprocess.run([sys.executable, "-c", script], cwd=BACKEND, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
