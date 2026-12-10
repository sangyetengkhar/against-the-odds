-- Against the Odds — PostgreSQL schema
-- Safe to run more than once: every object uses IF NOT EXISTS.
-- Run with:  psql "$DATABASE_URL" -f database/schema.sql
--       or:  npm run db:init   (from the server/ folder)

-- ---------------------------------------------------------------------------
-- users: registered accounts. Only a bcrypt hash of the password is stored.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
  id            SERIAL PRIMARY KEY,
  name          VARCHAR(60)  NOT NULL CHECK (char_length(trim(name)) >= 2),
  email         VARCHAR(255) NOT NULL,
  password_hash VARCHAR(255) NOT NULL,
  created_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- Emails are unique regardless of letter case.
CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_key ON users (LOWER(email));

-- ---------------------------------------------------------------------------
-- matches: a local copy of fixtures fetched from the football data provider.
-- Acts as a persistent cache (fewer external calls) and gives predictions a
-- real foreign key to point at.
-- Columns added beyond the original proposal (documented in the README):
--   provider — which data source the row came from ('football-data', 'api-football'
--              or 'fixtures' for fictional development data). External ids are only
--              unique within one provider, so (provider, external_match_id) is the key.
--   league_id, season, round, venue, competition_logo — used for filtering/display
--   home_team_id, away_team_id — needed to compute team statistics (provider-specific ids)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS matches (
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
  home_score        SMALLINT     CHECK (home_score >= 0),
  away_score        SMALLINT     CHECK (away_score >= 0),
  updated_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
  CHECK (home_team_id <> away_team_id)
);

-- Upgrade for databases created before multi-provider support. Safe to re-run:
-- existing rows keep their ids (so predictions stay linked); nothing is deleted.
-- Before this change only API-Football (real) and league 9999 (fictional) existed.
ALTER TABLE matches ADD COLUMN IF NOT EXISTS provider VARCHAR(20);
UPDATE matches SET provider = CASE WHEN league_id = 9999 THEN 'fixtures' ELSE 'api-football' END
WHERE provider IS NULL;
ALTER TABLE matches ALTER COLUMN provider SET NOT NULL;
ALTER TABLE matches DROP CONSTRAINT IF EXISTS matches_external_match_id_key; -- old single-provider key
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'matches_provider_check') THEN
    ALTER TABLE matches ADD CONSTRAINT matches_provider_check
      CHECK (provider IN ('football-data', 'api-football', 'fixtures'));
  END IF;
END $$;

-- External ids can't collide across providers: they are unique per provider.
CREATE UNIQUE INDEX IF NOT EXISTS matches_provider_external_id_key ON matches (provider, external_match_id);
DROP INDEX IF EXISTS matches_league_season_kickoff_idx; -- replaced by the provider-scoped index below
CREATE INDEX IF NOT EXISTS matches_provider_league_season_kickoff_idx ON matches (provider, league_id, season, kickoff_at);
CREATE INDEX IF NOT EXISTS matches_home_team_idx ON matches (home_team_id);
CREATE INDEX IF NOT EXISTS matches_away_team_idx ON matches (away_team_id);

-- ---------------------------------------------------------------------------
-- predictions: one prediction per user per match.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS predictions (
  id                   SERIAL PRIMARY KEY,
  user_id              INTEGER     NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  match_id             INTEGER     NOT NULL REFERENCES matches (id) ON DELETE CASCADE,
  predicted_outcome    VARCHAR(4)  NOT NULL CHECK (predicted_outcome IN ('HOME', 'DRAW', 'AWAY')),
  predicted_home_score SMALLINT    CHECK (predicted_home_score BETWEEN 0 AND 20),
  predicted_away_score SMALLINT    CHECK (predicted_away_score BETWEEN 0 AND 20),
  created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  -- A user may only have one prediction per match (edit it instead).
  CONSTRAINT predictions_user_match_key UNIQUE (user_id, match_id),
  -- Either both scores are given or neither is.
  CONSTRAINT predictions_score_pair_check CHECK (
    (predicted_home_score IS NULL) = (predicted_away_score IS NULL)
  ),
  -- If a score is given it must agree with the chosen outcome.
  CONSTRAINT predictions_score_matches_outcome_check CHECK (
    predicted_home_score IS NULL
    OR (predicted_outcome = 'HOME' AND predicted_home_score > predicted_away_score)
    OR (predicted_outcome = 'DRAW' AND predicted_home_score = predicted_away_score)
    OR (predicted_outcome = 'AWAY' AND predicted_home_score < predicted_away_score)
  )
);

CREATE INDEX IF NOT EXISTS predictions_user_idx ON predictions (user_id);
