"""Decisions that change a league table, the groups a source leaves out, and official rule evidence.

Revision ID: 0004_standings
Revises: 0003_historical_fixtures
Created: 2026-12-26

Additive for the application: users, matches and predictions are not touched.

League tables, knockout ties and aggregate scores are not stored. They are computed from the facts
known at a moment (app/canonical/standings.py and ties.py), so no stored final table can reach a
question about the past. What cannot be computed is stored here: decisions by a league or a court,
each with the date it became known.

- stages: two more names are allowed in `tiebreakers`, for conditions some regulations state.
- stage_rule_evidence: the edition of the regulations and the day it was read, required for 'official'.

See docs/football-data-foundation.md. The conventions of revision 0002 apply.

downgrade() drops the tables and columns with their data. Disposable databases only.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004_standings"
down_revision: str | None = "0003_historical_fixtures"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TIEBREAKERS = """
    ALTER TABLE stages
      DROP CONSTRAINT stages_tiebreakers_check,
      ADD CONSTRAINT stages_tiebreakers_check CHECK (
        cardinality(tiebreakers) >= 1
        AND array_position(tiebreakers, NULL) IS NULL
        AND tiebreakers <@ ARRAY[
          'goal_difference', 'goals_for', 'away_goals_for',
          'wins', 'away_wins',
          'head_to_head_points', 'head_to_head_goal_difference',
          'head_to_head_goals_for', 'head_to_head_away_goals_for',
          'head_to_head_among_still_tied',
          'opponents_points', 'opponents_goal_difference',
          'opponents_goals_for',
          'disciplinary', 'club_coefficient', 'drawing_of_lots',
          'only_if_decisive', 'play_off', 'play_off_for_title_or_relegation'{more}
        ]
      )
"""

UPGRADE = (
    # What follows 'only_after_all_meetings' applies once the tied teams have played all their matches
    # against each other; what follows 'only_when_complete', once the stage is finished.
    _TIEBREAKERS.format(more=", 'only_after_all_meetings', 'only_when_complete'"),
    """
    ALTER TABLE stage_rule_evidence
      ADD COLUMN edition TEXT,
      ADD COLUMN checked_on DATE,
      ADD CONSTRAINT stage_rule_evidence_official_check
        CHECK (status <> 'official' OR (edition IS NOT NULL AND checked_on IS NOT NULL))
    """,
    # Points deducted from a team, or given back (a deduction reduced on appeal is two rows).
    # decided_on: the date of the decision; announced_on: of its publication, where known.
    """
    CREATE TABLE standings_adjustments (
      id                 INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      season_id          INTEGER     NOT NULL,
      stage_id           INTEGER     NOT NULL,
      team_id            INTEGER     NOT NULL,
      points             SMALLINT    NOT NULL CONSTRAINT standings_adjustments_points_check CHECK (points <> 0),
      decided_on         DATE        NOT NULL,
      announced_on       DATE,
      effective_on       DATE        NOT NULL,
      decided_by         TEXT        NOT NULL,
      reason             TEXT        NOT NULL,
      status             TEXT        NOT NULL CONSTRAINT standings_adjustments_status_check
                                     CHECK (status IN ('official', 'secondary')),
      reference_url      TEXT        NOT NULL,
      availability       TEXT        NOT NULL CONSTRAINT standings_adjustments_availability_check
                                     CHECK (availability IN ('verified', 'reconstructed', 'unknown')),
      available_at       TIMESTAMPTZ,
      availability_basis TEXT        NOT NULL,
      CONSTRAINT standings_adjustments_identity_key UNIQUE (stage_id, team_id, decided_on),
      CONSTRAINT standings_adjustments_stage_fkey FOREIGN KEY (stage_id, season_id)
        REFERENCES stages (id, season_id),
      CONSTRAINT standings_adjustments_team_fkey FOREIGN KEY (season_id, team_id)
        REFERENCES season_teams (season_id, team_id),
      CONSTRAINT standings_adjustments_dates_check CHECK (announced_on >= decided_on AND effective_on >= decided_on),
      CONSTRAINT standings_adjustments_available_at_check
        CHECK ((availability = 'unknown') = (available_at IS NULL))
    )
    """,
    # Decisions on a match's result. awarded: the score was set by the decision. confirmed: an
    # abandoned match keeps its score. annulled: an earlier decision no longer applies.
    # before_*: the score that counted until the decision, if the match was finished.
    """
    CREATE TABLE fixture_rulings (
      id                 INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      fixture_id         INTEGER     NOT NULL CONSTRAINT fixture_rulings_fixture_id_fkey REFERENCES fixtures (id),
      decision           TEXT        NOT NULL CONSTRAINT fixture_rulings_decision_check
                                     CHECK (decision IN ('awarded', 'confirmed', 'annulled')),
      home_goals         SMALLINT,
      away_goals         SMALLINT,
      before_home        SMALLINT,
      before_away        SMALLINT,
      decided_on         DATE        NOT NULL,
      announced_on       DATE,
      decided_by         TEXT        NOT NULL,
      reason             TEXT        NOT NULL,
      status             TEXT        NOT NULL CONSTRAINT fixture_rulings_status_check
                                     CHECK (status IN ('official', 'secondary')),
      reference_url      TEXT        NOT NULL,
      availability       TEXT        NOT NULL CONSTRAINT fixture_rulings_availability_check
                                     CHECK (availability IN ('verified', 'reconstructed', 'unknown')),
      available_at       TIMESTAMPTZ,
      availability_basis TEXT        NOT NULL,
      CONSTRAINT fixture_rulings_identity_key UNIQUE (fixture_id, decided_on),
      CONSTRAINT fixture_rulings_scores_check CHECK (
        (decision = 'annulled') = (home_goals IS NULL) AND (home_goals IS NULL) = (away_goals IS NULL)
        AND (before_home IS NULL) = (before_away IS NULL)
        AND least(home_goals, away_goals, before_home, before_away) >= 0
      ),
      CONSTRAINT fixture_rulings_dates_check CHECK (announced_on >= decided_on),
      CONSTRAINT fixture_rulings_available_at_check CHECK ((availability = 'unknown') = (available_at IS NULL))
    )
    """,
    # Only for a group stage whose source does not name the groups.
    """
    CREATE TABLE stage_groups (
      stage_id           INTEGER     NOT NULL,
      season_id          INTEGER     NOT NULL,
      team_id            INTEGER     NOT NULL,
      group_label        TEXT        NOT NULL CONSTRAINT stage_groups_label_check CHECK (group_label ~ '^[A-Z]$'),
      status             TEXT        NOT NULL CONSTRAINT stage_groups_status_check
                                     CHECK (status IN ('official', 'secondary')),
      reference_url      TEXT        NOT NULL,
      availability       TEXT        NOT NULL CONSTRAINT stage_groups_availability_check
                                     CHECK (availability IN ('verified', 'reconstructed', 'unknown')),
      available_at       TIMESTAMPTZ,
      availability_basis TEXT        NOT NULL,
      CONSTRAINT stage_groups_pkey PRIMARY KEY (stage_id, team_id),
      CONSTRAINT stage_groups_stage_fkey FOREIGN KEY (stage_id, season_id) REFERENCES stages (id, season_id),
      CONSTRAINT stage_groups_team_fkey FOREIGN KEY (season_id, team_id) REFERENCES season_teams (season_id, team_id),
      CONSTRAINT stage_groups_available_at_check CHECK ((availability = 'unknown') = (available_at IS NULL))
    )
    """,
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    # Destructive: the tables and columns with their data. Disposable databases only.
    op.execute("DROP TABLE stage_groups, fixture_rulings, standings_adjustments")
    op.execute(
        "ALTER TABLE stage_rule_evidence DROP CONSTRAINT stage_rule_evidence_official_check, "
        "DROP COLUMN edition, DROP COLUMN checked_on"
    )
    op.execute(_TIEBREAKERS.format(more=""))
