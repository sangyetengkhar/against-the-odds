"""When a match really started, stopped and ended, and what was decided about an open issue.

Revision ID: 0005_match_events
Revises: 0004_standings
Created: 2026-12-27

Additive for the application: users, matches and predictions are not touched.

- fixture_events: planned kick-off, kick-off, abandonment, resumption and end of a match, for matches where
  the one time in fixture_schedules would hide a difference. A match without rows has no known difference.
- data_issues: a match that no usable source has (missing_match), and the decision taken about an issue
  that stays open. resolution still means that the issue is settled.

See docs/football-data-foundation.md. The conventions of revision 0002 apply.

downgrade() drops the table and columns with their data. Disposable databases only.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_match_events"
down_revision: str | None = "0004_standings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = """
    ALTER TABLE data_issues
      DROP CONSTRAINT data_issues_kind_check,
      ADD CONSTRAINT data_issues_kind_check CHECK (
        kind IN ('missing_score', 'cancelled', 'awarded', 'group_not_stated', 'correction', 'conflict'{more})
      )
"""

UPGRADE = (
    _KINDS.format(more=", 'missing_match'"),
    """
    ALTER TABLE data_issues
      ADD COLUMN decision TEXT,
      ADD COLUMN decided_on DATE,
      ADD CONSTRAINT data_issues_decision_check CHECK ((decision IS NULL) = (decided_on IS NULL))
    """,
    # event_at is only filled when the time itself is stated; otherwise only the day is known.
    """
    CREATE TABLE fixture_events (
      fixture_id         INTEGER     NOT NULL CONSTRAINT fixture_events_fixture_id_fkey REFERENCES fixtures (id),
      event              TEXT        NOT NULL CONSTRAINT fixture_events_event_check CHECK (
                                       event IN ('planned_kickoff', 'kickoff', 'abandoned', 'resumed', 'finished')
                                     ),
      event_date         DATE        NOT NULL,
      event_at           TIMESTAMPTZ,
      note               TEXT,
      status             TEXT        NOT NULL CONSTRAINT fixture_events_status_check
                                     CHECK (status IN ('official', 'secondary')),
      reference_url      TEXT        NOT NULL,
      availability       TEXT        NOT NULL CONSTRAINT fixture_events_availability_check
                                     CHECK (availability IN ('verified', 'reconstructed', 'unknown')),
      available_at       TIMESTAMPTZ,
      availability_basis TEXT        NOT NULL,
      CONSTRAINT fixture_events_pkey PRIMARY KEY (fixture_id, event),
      CONSTRAINT fixture_events_available_at_check CHECK ((availability = 'unknown') = (available_at IS NULL))
    )
    """,
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    # Destructive: the table and columns with their data. Disposable databases only.
    op.execute("DROP TABLE fixture_events")
    op.execute(
        "ALTER TABLE data_issues DROP CONSTRAINT data_issues_decision_check, DROP COLUMN decision, "
        "DROP COLUMN decided_on"
    )
    op.execute(_KINDS.format(more=""))
