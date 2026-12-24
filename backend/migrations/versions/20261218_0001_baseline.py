"""Baseline: the schema of database/schema.sql as it stands at v1.0.0 and on develop.

Revision ID: 0001_baseline
Revises: (none)
Created: 2026-12-18

IMMUTABLE. This revision describes the schema every existing database already has. A new
database gets it by upgrading; an existing one (created by schema.sql) is adopted by stamping
it, only after app.db.migrations has found its catalog identical to
migrations/catalog/0001_baseline.json. Never edit this file, even to fix a comment: a test
pins its hash. Change the schema with a new revision.

The statements are schema.sql's tables, indexes and constraints written out once, without
IF NOT EXISTS and without the upgrade steps for older databases. Constraint names are given
explicitly, with the names PostgreSQL generated for schema.sql, so that both produce the same
catalog (tests/test_migrations.py compares them). Columns keep SERIAL, as in schema.sql.

downgrade() drops every application table and its data. It exists for tests on disposable
databases; never run it against a database whose data matters.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001_baseline"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE = (
    """
    CREATE TABLE users (
      id            SERIAL PRIMARY KEY,
      name          VARCHAR(60)  NOT NULL CONSTRAINT users_name_check CHECK (char_length(trim(name)) >= 2),
      email         VARCHAR(255) NOT NULL,
      password_hash VARCHAR(255) NOT NULL,
      created_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE UNIQUE INDEX users_email_lower_key ON users (LOWER(email))",
    """
    CREATE TABLE matches (
      id                SERIAL PRIMARY KEY,
      provider          VARCHAR(20)  NOT NULL,
      external_match_id INTEGER      NOT NULL,
      league_id         INTEGER      NOT NULL,
      season            INTEGER      NOT NULL,
      competition       VARCHAR(120) NOT NULL,
      competition_logo  TEXT,
      round             VARCHAR(80),
      venue             VARCHAR(160),
      home_team_id      INTEGER      NOT NULL,
      home_team         VARCHAR(120) NOT NULL,
      home_team_logo    TEXT,
      away_team_id      INTEGER      NOT NULL,
      away_team         VARCHAR(120) NOT NULL,
      away_team_logo    TEXT,
      kickoff_at        TIMESTAMPTZ  NOT NULL,
      status            VARCHAR(10)  NOT NULL,
      home_score        SMALLINT     CONSTRAINT matches_home_score_check CHECK (home_score >= 0),
      away_score        SMALLINT     CONSTRAINT matches_away_score_check CHECK (away_score >= 0),
      updated_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
      CONSTRAINT matches_check CHECK (home_team_id <> away_team_id)
    )
    """,
    """
    ALTER TABLE matches ADD CONSTRAINT matches_provider_check
      CHECK (provider IN ('football-data', 'api-football', 'fixtures'))
    """,
    "CREATE UNIQUE INDEX matches_provider_external_id_key ON matches (provider, external_match_id)",
    "CREATE INDEX matches_provider_league_season_kickoff_idx ON matches (provider, league_id, season, kickoff_at)",
    "CREATE INDEX matches_home_team_idx ON matches (home_team_id)",
    "CREATE INDEX matches_away_team_idx ON matches (away_team_id)",
    """
    CREATE TABLE predictions (
      id                   SERIAL PRIMARY KEY,
      user_id              INTEGER     NOT NULL CONSTRAINT predictions_user_id_fkey
                                       REFERENCES users (id) ON DELETE CASCADE,
      match_id             INTEGER     NOT NULL CONSTRAINT predictions_match_id_fkey
                                       REFERENCES matches (id) ON DELETE CASCADE,
      predicted_outcome    VARCHAR(4)  NOT NULL CONSTRAINT predictions_predicted_outcome_check
                                       CHECK (predicted_outcome IN ('HOME', 'DRAW', 'AWAY')),
      predicted_home_score SMALLINT    CONSTRAINT predictions_predicted_home_score_check
                                       CHECK (predicted_home_score BETWEEN 0 AND 20),
      predicted_away_score SMALLINT    CONSTRAINT predictions_predicted_away_score_check
                                       CHECK (predicted_away_score BETWEEN 0 AND 20),
      created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
      CONSTRAINT predictions_user_match_key UNIQUE (user_id, match_id),
      CONSTRAINT predictions_score_pair_check CHECK (
        (predicted_home_score IS NULL) = (predicted_away_score IS NULL)
      ),
      CONSTRAINT predictions_score_matches_outcome_check CHECK (
        predicted_home_score IS NULL
        OR (predicted_outcome = 'HOME' AND predicted_home_score > predicted_away_score)
        OR (predicted_outcome = 'DRAW' AND predicted_home_score = predicted_away_score)
        OR (predicted_outcome = 'AWAY' AND predicted_home_score < predicted_away_score)
      )
    )
    """,
    "CREATE INDEX predictions_user_idx ON predictions (user_id)",
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    # Destructive: every application table and its rows. Disposable databases only.
    op.execute("DROP TABLE predictions, matches, users")
