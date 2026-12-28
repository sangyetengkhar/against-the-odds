"""Managers and their appointments, grounds and which one a team used.

Revision ID: 0006_managers_venues
Revises: 0005_match_events
Created: 2026-12-27

Additive for the application: users, matches and predictions are not touched.

A stated date is kept as the first and the last day it can mean: the same day twice when the day is
known, a whole month or year when only that is stated, both null when nothing is. No date is filled in.

- managers, venues: our own identities, linked to a source's identifiers.
- appointments and team_venues: one spell of a manager at a team, one ground of a team. What sources say
  about it, dates included, is in appointment_versions and team_venue_versions. Those tables only grow:
  the newest version of a statement that was available at a moment is the one that counts then. The end
  of a spell has its own time, so a question about an earlier day does not see it.
- venue_details, venue_names, venue_capacities: a name or a capacity without dates is today's.
- home_ground_checks: per season, whether a second publication confirms the ground we have.
- fixture_venues: a match at a ground that is not the home team's.

See docs/football-data-foundation.md. The conventions of revision 0002 apply.

downgrade() drops the tables with their data. Disposable databases only.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006_managers_venues"
down_revision: str | None = "0005_match_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ISSUE_KINDS = """
    ALTER TABLE data_issues
      DROP CONSTRAINT data_issues_kind_check,
      ADD CONSTRAINT data_issues_kind_check CHECK (
        kind IN ('missing_score', 'cancelled', 'awarded', 'group_not_stated', 'correction', 'conflict',
                 'missing_match'{more})
      )
"""


def _identity(name: str) -> str:
    return f"""
    CREATE TABLE {name}s (
      id   INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      name TEXT    NOT NULL CONSTRAINT {name}s_name_check CHECK (name <> '' AND name = btrim(name))
    )
    """


def _external_ids(name: str) -> str:
    return f"""
    CREATE TABLE {name}_external_ids (
      source_id   INTEGER     NOT NULL CONSTRAINT {name}_external_ids_source_id_fkey REFERENCES data_sources (id),
      external_id TEXT        NOT NULL,
      {name}_id   INTEGER     NOT NULL CONSTRAINT {name}_external_ids_{name}_id_fkey REFERENCES {name}s (id),
      linked_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT {name}_external_ids_pkey PRIMARY KEY (source_id, external_id)
    )
    """


def _revision(table: str) -> str:
    """Where a row comes from."""
    return f"""
      source_id          INTEGER     NOT NULL,
      source_revision_id INTEGER     NOT NULL,
      recorded_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT {table}_source_revision_fkey FOREIGN KEY (source_revision_id, source_id)
        REFERENCES source_revisions (id, source_id)"""


def _availability(table: str) -> str:
    return f"""
      availability       TEXT        NOT NULL CONSTRAINT {table}_availability_check
                                     CHECK (availability IN ('verified', 'reconstructed', 'unknown')),
      available_at       TIMESTAMPTZ,
      availability_basis TEXT        NOT NULL,
      CONSTRAINT {table}_available_at_check CHECK ((availability = 'unknown') = (available_at IS NULL)),"""


def _dates(table: str) -> str:
    return f"""
      start_earliest     DATE,
      start_latest       DATE,
      end_earliest       DATE,
      end_latest         DATE,
      CONSTRAINT {table}_dates_check CHECK (
        (start_earliest IS NULL) = (start_latest IS NULL) AND start_earliest <= start_latest
        AND (end_earliest IS NULL) = (end_latest IS NULL) AND end_earliest <= end_latest
        AND start_earliest <= end_latest
      ),"""


def _spell(table: str) -> str:
    # end_state 'not_stated': the source gives no end, which does not mean that the spell goes on.
    # stated_by: whose page has the statement. accepted: at most one statement per spell counts.
    return f"""{_dates(table)}
      end_state          TEXT        NOT NULL CONSTRAINT {table}_end_state_check
                                     CHECK (end_state IN ('dated', 'not_stated', 'unknown')),
      end_available_at   TIMESTAMPTZ,
      statement_id       TEXT        NOT NULL,
      stated_by          TEXT        NOT NULL CONSTRAINT {table}_stated_by_check
                                     CHECK (stated_by IN ('team', 'person', 'venue')),
      accepted           BOOLEAN     NOT NULL,
      note               TEXT,
      evidence           TEXT        NOT NULL CONSTRAINT {table}_evidence_check
                                     CHECK (evidence IN ('referenced', 'wikipedia', 'none')),
      reference_url      TEXT,
      CONSTRAINT {table}_statement_key UNIQUE (statement_id, source_revision_id),
      CONSTRAINT {table}_end_check CHECK (
        (end_state = 'dated') = (end_earliest IS NOT NULL) AND (end_state = 'dated') = (end_available_at IS NOT NULL)
      ),
      CONSTRAINT {table}_start_known_check CHECK (availability = 'unknown' OR start_earliest IS NOT NULL),
      {_availability(table)}{_revision(table)}"""


UPGRADE = (
    _identity("manager"),
    _external_ids("manager"),
    "CREATE INDEX manager_external_ids_manager_idx ON manager_external_ids (manager_id)",
    _identity("venue"),
    _external_ids("venue"),
    "CREATE INDEX venue_external_ids_venue_idx ON venue_external_ids (venue_id)",
    # A manager who returns to a team has a second row.
    """
    CREATE TABLE appointments (
      id         INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      team_id    INTEGER NOT NULL CONSTRAINT appointments_team_id_fkey REFERENCES teams (id),
      manager_id INTEGER NOT NULL CONSTRAINT appointments_manager_id_fkey REFERENCES managers (id)
    )
    """,
    "CREATE INDEX appointments_team_idx ON appointments (team_id)",
    "CREATE INDEX appointments_manager_idx ON appointments (manager_id)",
    # start_basis: what the start date is. Wikidata does not say, so its dates are 'not_stated': they may be the
    # announcement, the start of the contract or the first working day. announced_on only if a source gives it.
    f"""
    CREATE TABLE appointment_versions (
      id                 INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      appointment_id     INTEGER     NOT NULL CONSTRAINT appointment_versions_appointment_id_fkey
                                     REFERENCES appointments (id),
      role               TEXT        NOT NULL CONSTRAINT appointment_versions_role_check
                                     CHECK (role IN ('permanent', 'interim', 'caretaker', 'not_stated')),
      start_basis        TEXT        NOT NULL CONSTRAINT appointment_versions_start_basis_check
                                     CHECK (start_basis IN ('first_day', 'contract', 'announcement', 'not_stated')),
      announced_on       DATE,{_spell("appointment_versions")}
    )
    """,
    "CREATE INDEX appointment_versions_appointment_idx ON appointment_versions (appointment_id)",
    f"""
    CREATE TABLE venue_details (
      venue_id           INTEGER          NOT NULL CONSTRAINT venue_details_venue_id_fkey REFERENCES venues (id),
      latitude           DOUBLE PRECISION,
      longitude          DOUBLE PRECISION,
      opened_earliest    DATE,
      opened_latest      DATE,
      CONSTRAINT venue_details_pkey PRIMARY KEY (venue_id, source_revision_id),
      CONSTRAINT venue_details_position_check CHECK (
        (latitude IS NULL) = (longitude IS NULL)
        AND latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180
      ),
      CONSTRAINT venue_details_opened_check CHECK (
        (opened_earliest IS NULL) = (opened_latest IS NULL) AND opened_earliest <= opened_latest
      ),{_revision("venue_details")}
    )
    """,
    f"""
    CREATE TABLE venue_names (
      id                 INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      venue_id           INTEGER     NOT NULL CONSTRAINT venue_names_venue_id_fkey REFERENCES venues (id),
      name               TEXT        NOT NULL CONSTRAINT venue_names_name_check
                                     CHECK (name <> '' AND name = btrim(name)),
      kind               TEXT        NOT NULL CONSTRAINT venue_names_kind_check
                                     CHECK (kind IN ('label', 'alias', 'official')),
      language           TEXT        NOT NULL,{_dates("venue_names")}
      {_availability("venue_names")}{_revision("venue_names")}
    )
    """,
    "CREATE INDEX venue_names_venue_idx ON venue_names (venue_id)",
    f"""
    CREATE TABLE venue_capacities (
      id                 INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      venue_id           INTEGER     NOT NULL CONSTRAINT venue_capacities_venue_id_fkey REFERENCES venues (id),
      capacity           INTEGER     NOT NULL CONSTRAINT venue_capacities_capacity_check CHECK (capacity > 0),
      statement_id       TEXT        NOT NULL,
      preferred          BOOLEAN     NOT NULL,{_dates("venue_capacities")}
      {_availability("venue_capacities")}{_revision("venue_capacities")}
    )
    """,
    "CREATE INDEX venue_capacities_venue_idx ON venue_capacities (venue_id)",
    """
    CREATE TABLE team_venues (
      id       INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      team_id  INTEGER NOT NULL CONSTRAINT team_venues_team_id_fkey REFERENCES teams (id),
      venue_id INTEGER NOT NULL CONSTRAINT team_venues_venue_id_fkey REFERENCES venues (id)
    )
    """,
    "CREATE INDEX team_venues_team_idx ON team_venues (team_id)",
    "CREATE INDEX team_venues_venue_idx ON team_venues (venue_id)",
    f"""
    CREATE TABLE team_venue_versions (
      id                 INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      team_venue_id      INTEGER     NOT NULL CONSTRAINT team_venue_versions_team_venue_id_fkey
                                     REFERENCES team_venues (id),
      use                TEXT        NOT NULL CONSTRAINT team_venue_versions_use_check
                                     CHECK (use IN ('home', 'temporary')),{_spell("team_venue_versions")}
    )
    """,
    "CREATE INDEX team_venue_versions_team_venue_idx ON team_venue_versions (team_venue_id)",
    # confirmed: the publication names venue_id for the season. partly: more than one ground was used.
    # contradicted: it names a ground we have no licensed statement for, so the season's ground stays open.
    f"""
    CREATE TABLE home_ground_checks (
      season_id          INTEGER     NOT NULL,
      team_id            INTEGER     NOT NULL,
      result             TEXT        NOT NULL CONSTRAINT home_ground_checks_result_check
                                     CHECK (result IN ('confirmed', 'partly', 'contradicted')),
      venue_id           INTEGER     CONSTRAINT home_ground_checks_venue_id_fkey REFERENCES venues (id),
      note               TEXT,
      reference_url      TEXT        NOT NULL,
      checked_on         DATE        NOT NULL,
      CONSTRAINT home_ground_checks_pkey PRIMARY KEY (season_id, team_id),
      CONSTRAINT home_ground_checks_season_team_fkey FOREIGN KEY (season_id, team_id)
        REFERENCES season_teams (season_id, team_id),{_availability("home_ground_checks")}
      CONSTRAINT home_ground_checks_venue_check CHECK ((result = 'confirmed') = (venue_id IS NOT NULL))
    )
    """,
    f"""
    CREATE TABLE fixture_venues (
      fixture_id         INTEGER     NOT NULL CONSTRAINT fixture_venues_fixture_id_fkey REFERENCES fixtures (id),
      venue_id           INTEGER     NOT NULL CONSTRAINT fixture_venues_venue_id_fkey REFERENCES venues (id),
      neutral            BOOLEAN     NOT NULL,
      CONSTRAINT fixture_venues_pkey PRIMARY KEY (fixture_id),{_availability("fixture_venues")}
      {_revision("fixture_venues")}
    )
    """,
    # venue_unknown: the match was not at the home team's ground, and no licensed source says where it was.
    _ISSUE_KINDS.format(more=", 'venue_unknown'"),
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    # Destructive: the tables with their data. Disposable databases only.
    op.execute(
        "DROP TABLE fixture_venues, home_ground_checks, team_venue_versions, team_venues, venue_capacities, "
        "venue_names, venue_details, appointment_versions, appointments, venue_external_ids, venues, "
        "manager_external_ids, managers"
    )
    op.execute(_ISSUE_KINDS.format(more=""))
