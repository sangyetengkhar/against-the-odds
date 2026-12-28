"""Helpers for the tests of the canonical tables."""

import json
import os
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Connection, text

from app.canonical.openfootball import SourceFile, Supplement, read_football_txt, read_manifest, read_supplements
from app.db.engine import Database
from app.db.migrations import CANONICAL_TABLES


def empty_canonical_tables(database: Database) -> None:
    with database.transaction() as connection:
        for table in CANONICAL_TABLES:  # children first
            connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - module constant


def rows(connection: Connection, sql: str, **parameters: Any) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in connection.execute(text(sql), parameters)]


def counts(database: Database) -> dict[str, int]:
    with database.connect() as connection:
        return {
            table: connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608 - module constant
            for table in CANONICAL_TABLES
        }


# ---- small synthetic files in the source's formats ----


def entry(day: str, home: str, away: str, score: Any = None, **more: Any) -> dict[str, Any]:
    values = {"round": "Matchday 1", "date": day, "time": "15:00", "team1": home, "team2": away, "score": score}
    return {key: value for key, value in (values | more).items() if value is not None}


def league_file(*entries: dict[str, Any], year: int = 2024, revision: str = "a" * 40) -> tuple[SourceFile, bytes]:
    content = json.dumps({"name": "test", "matches": entries}).encode()
    return describe(
        content,
        competition="premier-league",
        year=year,
        revision=revision,
        teams=len({team for match in entries for team in (match["team1"], match["team2"])}),
        with_score=sum(bool(match.get("score")) for match in entries),
        stages={"regular-season": len(entries)},
    )


def cup_file(text_: str, year: int) -> tuple[SourceFile, bytes]:
    matches = read_football_txt(text_, year)
    stages: dict[str, int] = {}
    for match in matches:
        stages[match.stage] = stages.get(match.stage, 0) + 1
    teams = len({team for match in matches for team in (match.home, match.away)})
    return describe(
        text_.encode(),
        competition="champions-league",
        year=year,
        revision="a" * 40,
        teams=teams,
        with_score=len(matches),
        stages=stages,
    )


def describe(content: bytes, *, year: int, **values: Any) -> tuple[SourceFile, bytes]:
    file = SourceFile(
        start_year=year,
        repository="test",
        committed_at=datetime(2026, 1, 1, tzinfo=UTC),
        path=f"{year}/{values['competition']}.{'txt' if values['competition'] == 'champions-league' else 'json'}",
        sha256=sha256(content).hexdigest(),
        matches=sum(values["stages"].values()),
        **values,
    )
    return file, content


# ---- the real files: 36 seasons and the supplement (see import_openfootball.py). CI does not download them. ----

needs_pinned_files = pytest.mark.skipif(
    "OPENFOOTBALL_FILES" not in os.environ, reason="needs the pinned files (OPENFOOTBALL_FILES)"
)


def pinned_files() -> tuple[list[tuple[SourceFile, bytes]], list[tuple[Supplement, bytes]]]:
    folder = Path(os.environ["OPENFOOTBALL_FILES"])

    def content(file: SourceFile) -> bytes:
        return (folder / file.repository / file.path).read_bytes()

    files = [(file, content(file)) for file in read_manifest()]
    return files, [(supplement, content(supplement.file)) for supplement in read_supplements()]
