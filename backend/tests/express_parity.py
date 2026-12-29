"""Helpers shared by the comparisons with Express's recorded results (repository and football
parity, and the API contract). Express itself was retired in Stage 7; see
tests/EXPRESS_RECORDINGS.md for how the recordings were made.
"""

import json
import re
import time
from datetime import datetime
from typing import Any

from database_lifecycle import ProtectedTestDatabase

from app.config import Settings
from app.js_compat import to_iso_string
from app.test_database_guard import UnsafeTestDatabaseError

ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
START_ATTEMPTS = 10


def start_protected_lifecycle(settings: Settings) -> ProtectedTestDatabase:
    """Starts a protected lifecycle for a standalone comparison.

    The previous standalone test has closed its connections, but PostgreSQL can list a closing
    session for a few milliseconds longer, or be cleaning up after a large import, and the guard
    refuses while any other session is listed. Each attempt runs every check again; only that one
    refusal is retried, briefly.
    """
    for attempt in range(1, START_ATTEMPTS + 1):
        lifecycle = ProtectedTestDatabase(settings)
        try:
            lifecycle.start()
        except UnsafeTestDatabaseError as error:
            if not str(error).startswith("Other sessions are connected") or attempt == START_ATTEMPTS:
                raise
            time.sleep(0.2)
        else:
            return lifecycle
    raise AssertionError("unreachable")


def as_express_json(value: object) -> Any:
    """Round-trips through JSON, writing datetimes as JavaScript's Date#toJSON does."""

    def default(item: object) -> str:
        if isinstance(item, datetime):
            return to_iso_string(item)
        raise TypeError(f"not JSON serialisable: {type(item).__name__}")

    return json.loads(json.dumps(value, default=default))
