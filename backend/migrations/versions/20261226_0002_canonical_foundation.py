"""The foundation of the canonical football data: sources, seasons, formats and team identity.

Revision ID: 0002_canonical_foundation
Revises: 0001_baseline
Created: 2026-12-26

Additive: creates new tables only. users, matches and predictions, their rows and their
sequences are not touched, and the application runs unchanged with or without these tables.
docs/football-data-foundation.md explains the design.

Conventions of these tables:

- Text columns are TEXT, not VARCHAR(n). PostgreSQL rewrites `varchar_column IN (...)` with
  casts that change again after pg_dump and pg_restore, so a restored database no longer equals
  its catalog snapshot; the same check on TEXT is stable (a test re-creates every constraint
  from its own definition).
- A fact that a forecast could use has three availability columns: `availability` (verified,
  reconstructed or unknown), `available_at` and `availability_basis` (app/canonical/availability.py).
- A source's own identifier appears only in a mapping table, never as our id.
- No percent signs in the SQL: they are doubled or not depending on the caller's connection
  options, hence mod().
- Foreign keys do not cascade: deleting a source, season or team that is in use is refused.

downgrade() drops these tables and their rows. Disposable databases only.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_canonical_foundation"
down_revision: str | None = "0001_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE = (
    # ---- where data comes from, and what may be done with it ----
    """
    CREATE TABLE data_sources (
      id                    INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      key                   TEXT    NOT NULL CONSTRAINT data_sources_key_key UNIQUE
                                    CONSTRAINT data_sources_key_check CHECK (key ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
      name                  TEXT    NOT NULL,
      homepage_url          TEXT    NOT NULL,
      licence_name          TEXT    NOT NULL,
      licence_url           TEXT,
      attribution           TEXT,
      share_alike           BOOLEAN NOT NULL,
      delete_on_termination BOOLEAN NOT NULL,
      origin_note           TEXT,
      terms_reviewed_on     DATE    NOT NULL
    )
    """,
    """
    CREATE TABLE source_permissions (
      source_id  INTEGER NOT NULL CONSTRAINT source_permissions_source_id_fkey REFERENCES data_sources (id),
      operation  TEXT    NOT NULL CONSTRAINT source_permissions_operation_check
                         CHECK (operation IN ('collect', 'store', 'display', 'derive', 'train')),
      decision   TEXT    NOT NULL CONSTRAINT source_permissions_decision_check
                         CHECK (decision IN ('allowed', 'denied', 'unknown')),
      basis      TEXT    NOT NULL,
      CONSTRAINT source_permissions_pkey PRIMARY KEY (source_id, operation)
    )
    """,
    """
    CREATE TABLE source_revisions (
      id               INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      source_id        INTEGER     NOT NULL CONSTRAINT source_revisions_source_id_fkey REFERENCES data_sources (id),
      locator          TEXT        NOT NULL,
      revision         TEXT        NOT NULL,
      content_sha256   TEXT        NOT NULL CONSTRAINT source_revisions_content_sha256_check
                                   CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
      licence_name     TEXT        NOT NULL,
      source_timestamp TIMESTAMPTZ,
      retrieved_at     TIMESTAMPTZ NOT NULL,
      CONSTRAINT source_revisions_locator_revision_key UNIQUE (source_id, locator, revision),
      CONSTRAINT source_revisions_id_source_key UNIQUE (id, source_id)
    )
    """,
    """
    CREATE TABLE ingestion_runs (
      id                 INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      source_id          INTEGER     NOT NULL CONSTRAINT ingestion_runs_source_id_fkey REFERENCES data_sources (id),
      source_revision_id INTEGER,
      job                TEXT        NOT NULL,
      scope              TEXT        NOT NULL,
      status             TEXT        NOT NULL CONSTRAINT ingestion_runs_status_check
                                     CHECK (status IN ('succeeded', 'failed')),
      started_at         TIMESTAMPTZ NOT NULL,
      finished_at        TIMESTAMPTZ NOT NULL,
      inserted           INTEGER     NOT NULL DEFAULT 0,
      updated            INTEGER     NOT NULL DEFAULT 0,
      unchanged          INTEGER     NOT NULL DEFAULT 0,
      error              TEXT,
      CONSTRAINT ingestion_runs_source_revision_fkey FOREIGN KEY (source_revision_id, source_id)
        REFERENCES source_revisions (id, source_id),
      CONSTRAINT ingestion_runs_time_check CHECK (finished_at >= started_at),
      CONSTRAINT ingestion_runs_counts_check CHECK (inserted >= 0 AND updated >= 0 AND unchanged >= 0),
      CONSTRAINT ingestion_runs_error_check CHECK ((status = 'failed') = (error IS NOT NULL))
    )
    """,
    # ---- competitions, seasons and their formats ----
    """
    CREATE TABLE competitions (
      id           INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      key          TEXT    NOT NULL CONSTRAINT competitions_key_key UNIQUE
                           CONSTRAINT competitions_key_check CHECK (key ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
      name         TEXT    NOT NULL,
      kind         TEXT    NOT NULL CONSTRAINT competitions_kind_check
                           CHECK (kind IN ('domestic_league', 'domestic_cup', 'international_cup')),
      country_code TEXT    CONSTRAINT competitions_country_code_check CHECK (country_code ~ '^[A-Z]{3}$'),
      time_zone    TEXT    NOT NULL,
      CONSTRAINT competitions_country_check CHECK ((kind = 'international_cup') = (country_code IS NULL))
    )
    """,
    """
    CREATE TABLE competition_external_ids (
      source_id      INTEGER NOT NULL CONSTRAINT competition_external_ids_source_id_fkey REFERENCES data_sources (id),
      external_id    TEXT    NOT NULL,
      competition_id INTEGER NOT NULL CONSTRAINT competition_external_ids_competition_id_fkey
                             REFERENCES competitions (id),
      CONSTRAINT competition_external_ids_pkey PRIMARY KEY (source_id, external_id)
    )
    """,
    """
    CREATE TABLE seasons (
      id             INTEGER  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      competition_id INTEGER  NOT NULL CONSTRAINT seasons_competition_id_fkey REFERENCES competitions (id),
      start_year     SMALLINT NOT NULL CONSTRAINT seasons_start_year_check CHECK (start_year BETWEEN 1850 AND 2200),
      end_year       SMALLINT NOT NULL,
      starts_on      DATE,
      ends_on        DATE,
      CONSTRAINT seasons_competition_start_year_key UNIQUE (competition_id, start_year),
      CONSTRAINT seasons_end_year_check CHECK (end_year IN (start_year, start_year + 1)),
      CONSTRAINT seasons_dates_check CHECK (ends_on >= starts_on)
    )
    """,
    # One row per phase of a season, with that season's own rules. Table phases (league, groups)
    # have points and tie-breakers; knockout phases have legs and the ways a tie is decided.
    """
    CREATE TABLE stages (
      id                              INTEGER  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      season_id                       INTEGER  NOT NULL CONSTRAINT stages_season_id_fkey REFERENCES seasons (id),
      key                             TEXT     NOT NULL CONSTRAINT stages_key_check
                                               CHECK (key ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
      name                            TEXT     NOT NULL,
      kind                            TEXT     NOT NULL CONSTRAINT stages_kind_check
                                               CHECK (kind IN ('league', 'groups', 'knockout')),
      position                        SMALLINT NOT NULL CONSTRAINT stages_position_check CHECK (position >= 1),
      team_count                      SMALLINT NOT NULL CONSTRAINT stages_team_count_check CHECK (team_count >= 2),
      group_count                     SMALLINT CONSTRAINT stages_group_count_check
                                               CHECK (group_count >= 2 AND mod(team_count, group_count) = 0),
      matches_per_team                SMALLINT CONSTRAINT stages_matches_per_team_check
                                               CHECK (matches_per_team >= 1
                                                  AND mod(team_count * matches_per_team, 2) = 0),
      points_win                      SMALLINT,
      points_draw                     SMALLINT,
      tiebreakers                     TEXT[]   CONSTRAINT stages_tiebreakers_check CHECK (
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
                                                   'only_if_decisive', 'play_off', 'play_off_for_title_or_relegation'
                                                 ]
                                               ),
      head_to_head_after_all_meetings BOOLEAN,
      legs                            SMALLINT CONSTRAINT stages_legs_check CHECK (legs IN (1, 2)),
      away_goals_rule                 BOOLEAN,
      extra_time                      BOOLEAN,
      penalties                       BOOLEAN,
      neutral_venue                   BOOLEAN,
      reference_url                   TEXT     NOT NULL,
      availability                    TEXT     NOT NULL CONSTRAINT stages_availability_check
                                               CHECK (availability IN ('verified', 'reconstructed', 'unknown')),
      available_at                    TIMESTAMPTZ,
      availability_basis              TEXT     NOT NULL,
      CONSTRAINT stages_season_key_key UNIQUE (season_id, key),
      CONSTRAINT stages_season_position_key UNIQUE (season_id, position),
      CONSTRAINT stages_id_season_key UNIQUE (id, season_id),
      CONSTRAINT stages_groups_check CHECK ((kind = 'groups') = (group_count IS NOT NULL)),
      CONSTRAINT stages_table_rules_check CHECK (
        num_nonnulls(matches_per_team, points_win, points_draw, tiebreakers, head_to_head_after_all_meetings)
        = CASE WHEN kind = 'knockout' THEN 0 ELSE 5 END
      ),
      CONSTRAINT stages_points_check CHECK (points_win > points_draw AND points_draw >= 0),
      CONSTRAINT stages_knockout_rules_check CHECK (
        num_nonnulls(legs, away_goals_rule, extra_time, penalties, neutral_venue)
        = CASE WHEN kind = 'knockout' THEN 5 ELSE 0 END
      ),
      CONSTRAINT stages_knockout_teams_check CHECK (kind <> 'knockout' OR mod(team_count, 2) = 0),
      CONSTRAINT stages_away_goals_check CHECK (NOT away_goals_rule OR legs = 2),
      CONSTRAINT stages_available_at_check CHECK ((availability = 'unknown') = (available_at IS NULL))
    )
    """,
    # What a finishing position in a table phase leads to. One row per position, so two outcomes
    # can never overlap; a position without a row leads to nothing.
    """
    CREATE TABLE stage_outcomes (
      stage_id      INTEGER  NOT NULL,
      season_id     INTEGER  NOT NULL,
      position      SMALLINT NOT NULL CONSTRAINT stage_outcomes_position_check CHECK (position >= 1),
      outcome       TEXT     NOT NULL CONSTRAINT stage_outcomes_outcome_check CHECK (
                               outcome IN ('advances', 'other_competition', 'relegated', 'relegation_play_off')
                             ),
      next_stage_id INTEGER,
      CONSTRAINT stage_outcomes_pkey PRIMARY KEY (stage_id, position),
      CONSTRAINT stage_outcomes_stage_fkey FOREIGN KEY (stage_id, season_id) REFERENCES stages (id, season_id),
      CONSTRAINT stage_outcomes_next_stage_fkey FOREIGN KEY (next_stage_id, season_id)
        REFERENCES stages (id, season_id),
      CONSTRAINT stage_outcomes_next_stage_check CHECK (
        (outcome = 'advances') = (next_stage_id IS NOT NULL) AND next_stage_id IS DISTINCT FROM stage_id
      )
    )
    """,
    # ---- teams, their names and identifiers in each source, and participation ----
    """
    CREATE TABLE teams (
      id           INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      name         TEXT    NOT NULL,
      country_code TEXT    NOT NULL CONSTRAINT teams_country_code_check CHECK (country_code ~ '^[A-Z]{3}$'),
      CONSTRAINT teams_name_check CHECK (name <> '' AND name = btrim(name)),
      CONSTRAINT teams_country_name_key UNIQUE (country_code, name)
    )
    """,
    # country_code here is the one the source writes beside the name (AS Monaco is MCO in some
    # files and FRA in others), so it may differ from the team's own.
    """
    CREATE TABLE team_names (
      source_id    INTEGER NOT NULL CONSTRAINT team_names_source_id_fkey REFERENCES data_sources (id),
      country_code TEXT    NOT NULL CONSTRAINT team_names_country_code_check CHECK (country_code ~ '^[A-Z]{3}$'),
      name         TEXT    NOT NULL CONSTRAINT team_names_name_check CHECK (name <> '' AND name = btrim(name)),
      team_id      INTEGER NOT NULL CONSTRAINT team_names_team_id_fkey REFERENCES teams (id),
      CONSTRAINT team_names_pkey PRIMARY KEY (source_id, country_code, name)
    )
    """,
    "CREATE INDEX team_names_team_idx ON team_names (team_id)",
    """
    CREATE TABLE team_external_ids (
      source_id   INTEGER     NOT NULL CONSTRAINT team_external_ids_source_id_fkey REFERENCES data_sources (id),
      external_id TEXT        NOT NULL,
      team_id     INTEGER     NOT NULL CONSTRAINT team_external_ids_team_id_fkey REFERENCES teams (id),
      method      TEXT        NOT NULL CONSTRAINT team_external_ids_method_check
                              CHECK (method IN ('source_id', 'exact_name', 'reviewed')),
      linked_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT team_external_ids_pkey PRIMARY KEY (source_id, external_id)
    )
    """,
    "CREATE INDEX team_external_ids_team_idx ON team_external_ids (team_id)",
    # One row per team and season, so a team can take part in several competitions at once.
    # Promotion and relegation are derived by comparing seasons, never stored.
    """
    CREATE TABLE season_teams (
      season_id          INTEGER     NOT NULL CONSTRAINT season_teams_season_id_fkey REFERENCES seasons (id),
      team_id            INTEGER     NOT NULL CONSTRAINT season_teams_team_id_fkey REFERENCES teams (id),
      source_id          INTEGER     NOT NULL CONSTRAINT season_teams_source_id_fkey REFERENCES data_sources (id),
      source_revision_id INTEGER,
      availability       TEXT        NOT NULL CONSTRAINT season_teams_availability_check
                                     CHECK (availability IN ('verified', 'reconstructed', 'unknown')),
      available_at       TIMESTAMPTZ,
      availability_basis TEXT        NOT NULL,
      recorded_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT season_teams_pkey PRIMARY KEY (season_id, team_id),
      CONSTRAINT season_teams_source_revision_fkey FOREIGN KEY (source_revision_id, source_id)
        REFERENCES source_revisions (id, source_id),
      CONSTRAINT season_teams_available_at_check CHECK ((availability = 'unknown') = (available_at IS NULL))
    )
    """,
    "CREATE INDEX season_teams_team_idx ON season_teams (team_id)",
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    # Destructive: the canonical tables and their rows. Disposable databases only.
    op.execute(
        "DROP TABLE season_teams, team_external_ids, team_names, teams, stage_outcomes, stages, seasons, "
        "competition_external_ids, competitions, ingestion_runs, source_revisions, source_permissions, data_sources"
    )
