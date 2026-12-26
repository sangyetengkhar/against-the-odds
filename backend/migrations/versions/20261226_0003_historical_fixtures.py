"""Fixtures with every version of their schedule and result, data issues and rule evidence.

Revision ID: 0003_historical_fixtures
Revises: 0002_canonical_foundation
Created: 2026-12-26

Additive for the application: users, matches and predictions are not touched. Two canonical tables
get new columns:

- team_names: how the spelling was tied to the team. Required, and the table is empty until the
  first import, so no existing row needs a value (the migration fails, unchanged, if one exists).
- competition_external_ids: the time zone in which a source writes a competition's kick-off times.

See docs/football-data-foundation.md. The conventions of revision 0002 apply.

downgrade() drops the tables and columns with their data. Disposable databases only.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_historical_fixtures"
down_revision: str | None = "0002_canonical_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE = (
    """
    ALTER TABLE team_names
      ADD COLUMN method TEXT NOT NULL
        CONSTRAINT team_names_method_check CHECK (method IN ('source_list', 'reviewed')),
      ADD COLUMN evidence TEXT NOT NULL
    """,
    """
    ALTER TABLE competition_external_ids
      ADD COLUMN time_zone TEXT,
      ADD COLUMN time_zone_basis TEXT,
      ADD CONSTRAINT competition_external_ids_time_zone_check
        CHECK ((time_zone IS NULL) = (time_zone_basis IS NULL))
    """,
    # How far each rule of a stage has been checked. Only 'official' means verified.
    """
    CREATE TABLE stage_rule_evidence (
      stage_id      INTEGER NOT NULL CONSTRAINT stage_rule_evidence_stage_id_fkey REFERENCES stages (id),
      rule          TEXT    NOT NULL CONSTRAINT stage_rule_evidence_rule_check CHECK (
                              rule IN ('format', 'points', 'tiebreakers', 'head_to_head_timing', 'outcomes', 'legs',
                                       'away_goals', 'extra_time_and_penalties', 'neutral_venue')
                            ),
      status        TEXT    NOT NULL CONSTRAINT stage_rule_evidence_status_check
                            CHECK (status IN ('official', 'secondary', 'assumed')),
      reference_url TEXT,
      note          TEXT,
      CONSTRAINT stage_rule_evidence_pkey PRIMARY KEY (stage_id, rule),
      CONSTRAINT stage_rule_evidence_basis_check CHECK (
        CASE WHEN status = 'assumed' THEN note IS NOT NULL ELSE reference_url IS NOT NULL END
      )
    )
    """,
    # A fixture's identity never includes its date: a postponed match is still the same match.
    # Both teams must take part in the season, and the stage must belong to it.
    """
    CREATE TABLE fixtures (
      id           INTEGER  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      season_id    INTEGER  NOT NULL,
      stage_id     INTEGER  NOT NULL,
      home_team_id INTEGER  NOT NULL,
      away_team_id INTEGER  NOT NULL,
      occurrence   SMALLINT NOT NULL DEFAULT 1 CONSTRAINT fixtures_occurrence_check CHECK (occurrence >= 1),
      CONSTRAINT fixtures_identity_key UNIQUE (stage_id, home_team_id, away_team_id, occurrence),
      CONSTRAINT fixtures_teams_check CHECK (home_team_id <> away_team_id),
      CONSTRAINT fixtures_stage_fkey FOREIGN KEY (stage_id, season_id) REFERENCES stages (id, season_id),
      CONSTRAINT fixtures_home_team_fkey FOREIGN KEY (season_id, home_team_id)
        REFERENCES season_teams (season_id, team_id),
      CONSTRAINT fixtures_away_team_fkey FOREIGN KEY (season_id, away_team_id)
        REFERENCES season_teams (season_id, team_id)
    )
    """,
    "CREATE INDEX fixtures_home_team_idx ON fixtures (season_id, home_team_id)",
    "CREATE INDEX fixtures_away_team_idx ON fixtures (season_id, away_team_id)",
    # Versions are only ever added. `accepted` versions are the project's own data; the others are
    # what another source said, kept beside it. The newest accepted version is the current one.
    #
    # The date and time are as the source writes them. kickoff_at exists only when a time does.
    # time_carried: the source leaves out the time of a match that starts with the one before it.
    """
    CREATE TABLE fixture_schedules (
      id                 INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      fixture_id         INTEGER     NOT NULL CONSTRAINT fixture_schedules_fixture_id_fkey REFERENCES fixtures (id),
      source_id          INTEGER     NOT NULL,
      source_revision_id INTEGER     NOT NULL,
      accepted           BOOLEAN     NOT NULL,
      kickoff_precision  TEXT        NOT NULL CONSTRAINT fixture_schedules_precision_check
                                     CHECK (kickoff_precision IN ('time', 'time_carried', 'date', 'unknown')),
      kickoff_date       DATE,
      kickoff_time       TIME,
      kickoff_at         TIMESTAMPTZ,
      round_label        TEXT,
      matchday           SMALLINT    CONSTRAINT fixture_schedules_matchday_check CHECK (matchday >= 1),
      group_label        TEXT,
      availability       TEXT        NOT NULL CONSTRAINT fixture_schedules_availability_check
                                     CHECK (availability IN ('verified', 'reconstructed', 'unknown')),
      available_at       TIMESTAMPTZ,
      availability_basis TEXT        NOT NULL,
      recorded_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT fixture_schedules_source_revision_fkey FOREIGN KEY (source_revision_id, source_id)
        REFERENCES source_revisions (id, source_id),
      CONSTRAINT fixture_schedules_revision_key UNIQUE (fixture_id, source_revision_id),
      CONSTRAINT fixture_schedules_available_at_check CHECK ((availability = 'unknown') = (available_at IS NULL)),
      CONSTRAINT fixture_schedules_date_check CHECK ((kickoff_precision = 'unknown') = (kickoff_date IS NULL)),
      CONSTRAINT fixture_schedules_time_check CHECK (
        (kickoff_precision IN ('time', 'time_carried')) = (kickoff_time IS NOT NULL)
        AND (kickoff_time IS NULL) = (kickoff_at IS NULL)
      )
    )
    """,
    # full_time is the score after 90 minutes, extra_time after 120, penalties the shoot-out alone.
    # A score the source does not state stays null, including a half-time score that a goalless
    # full-time score implies.
    """
    CREATE TABLE fixture_results (
      id                 INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      fixture_id         INTEGER     NOT NULL CONSTRAINT fixture_results_fixture_id_fkey REFERENCES fixtures (id),
      source_id          INTEGER     NOT NULL,
      source_revision_id INTEGER     NOT NULL,
      accepted           BOOLEAN     NOT NULL,
      outcome            TEXT        NOT NULL CONSTRAINT fixture_results_outcome_check
                                     CHECK (outcome IN ('played', 'awarded', 'cancelled', 'not_reported')),
      half_time_home     SMALLINT,
      half_time_away     SMALLINT,
      full_time_home     SMALLINT,
      full_time_away     SMALLINT,
      extra_time_home    SMALLINT,
      extra_time_away    SMALLINT,
      penalties_home     SMALLINT,
      penalties_away     SMALLINT,
      availability       TEXT        NOT NULL CONSTRAINT fixture_results_availability_check
                                     CHECK (availability IN ('verified', 'reconstructed', 'unknown')),
      available_at       TIMESTAMPTZ,
      availability_basis TEXT        NOT NULL,
      recorded_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT fixture_results_source_revision_fkey FOREIGN KEY (source_revision_id, source_id)
        REFERENCES source_revisions (id, source_id),
      CONSTRAINT fixture_results_revision_key UNIQUE (fixture_id, source_revision_id),
      CONSTRAINT fixture_results_available_at_check CHECK ((availability = 'unknown') = (available_at IS NULL)),
      CONSTRAINT fixture_results_scores_check CHECK (
        least(half_time_home, half_time_away, full_time_home, full_time_away,
              extra_time_home, extra_time_away, penalties_home, penalties_away) >= 0
      ),
      CONSTRAINT fixture_results_pairs_check CHECK (
        (half_time_home IS NULL) = (half_time_away IS NULL) AND (full_time_home IS NULL) = (full_time_away IS NULL)
        AND (extra_time_home IS NULL) = (extra_time_away IS NULL)
        AND (penalties_home IS NULL) = (penalties_away IS NULL)
      ),
      CONSTRAINT fixture_results_outcome_scores_check CHECK (
        (outcome IN ('played', 'awarded')) = (full_time_home IS NOT NULL)
        AND (full_time_home IS NOT NULL
             OR num_nonnulls(half_time_home, extra_time_home, penalties_home) = 0)
      ),
      CONSTRAINT fixture_results_awarded_check CHECK (
        outcome <> 'awarded' OR num_nonnulls(half_time_home, extra_time_home, penalties_home) = 0
      ),
      CONSTRAINT fixture_results_order_check CHECK (
        (half_time_home IS NULL OR (half_time_home <= full_time_home AND half_time_away <= full_time_away))
        AND (extra_time_home IS NULL OR (extra_time_home >= full_time_home AND extra_time_away >= full_time_away))
      ),
      CONSTRAINT fixture_results_penalties_check CHECK (penalties_home <> penalties_away)
    )
    """,
    # Gaps, corrections and disagreements, so none of them is silent. season_id is set for every
    # issue, fixture_id when it concerns one match.
    """
    CREATE TABLE data_issues (
      id                 INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      season_id          INTEGER     NOT NULL CONSTRAINT data_issues_season_id_fkey REFERENCES seasons (id),
      fixture_id         INTEGER     CONSTRAINT data_issues_fixture_id_fkey REFERENCES fixtures (id),
      source_revision_id INTEGER     NOT NULL CONSTRAINT data_issues_source_revision_id_fkey
                                     REFERENCES source_revisions (id),
      kind               TEXT        NOT NULL CONSTRAINT data_issues_kind_check CHECK (
                                       kind IN ('missing_score', 'cancelled', 'awarded', 'group_not_stated',
                                                'correction', 'conflict')
                                     ),
      detail             TEXT        NOT NULL,
      detected_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
      resolved_at        TIMESTAMPTZ,
      resolution         TEXT,
      CONSTRAINT data_issues_resolution_check CHECK ((resolved_at IS NULL) = (resolution IS NULL))
    )
    """,
    "CREATE INDEX data_issues_season_idx ON data_issues (season_id)",
    "CREATE INDEX data_issues_fixture_idx ON data_issues (fixture_id)",
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    # Destructive: the tables and columns with their data. Disposable databases only.
    op.execute("DROP TABLE data_issues, fixture_results, fixture_schedules, fixtures, stage_rule_evidence")
    op.execute("ALTER TABLE competition_external_ids DROP COLUMN time_zone, DROP COLUMN time_zone_basis")
    op.execute("ALTER TABLE team_names DROP COLUMN method, DROP COLUMN evidence")
