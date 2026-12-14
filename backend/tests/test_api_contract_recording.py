"""Checks that api_contract/expected_express.json is what Express returns today.

Runs `record_express.mjs --check` with Node.js 26 (skipped without it): the script records the
unchanged Express API on a freshly reset against_the_odds_test, under the Express safeguards
and the shared lock, and fails if the committed recording differs. test_api_contract.py
compares the Python API with that recording; it keeps working once Express is retired, when
this check and the recorder are removed (Stage 7).

To update the recording after an approved change to the scenario (or to Express), run from
the repository root with Node 26, never while other database tests run:

    node backend/tests/api_contract/record_express.mjs
"""

from pathlib import Path

import pytest
from express_parity import run_node_script, start_after_express_exits

from app.config import Settings

pytestmark = [pytest.mark.database, pytest.mark.standalone_database]

RECORDER = Path(__file__).parent / "api_contract" / "record_express.mjs"


def test_the_express_recording_is_current(database_settings: Settings) -> None:
    run_node_script(RECORDER, "--check")

    # The recorder has released the shared lock and closed its sessions: the protected
    # lifecycle can claim the database again (every guard check runs).
    start_after_express_exits(database_settings).stop()
