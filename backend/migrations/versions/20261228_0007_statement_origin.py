"""Where Wikidata says that a ground's details come from.

Revision ID: 0007_statement_origin
Revises: 0006_managers_venues
Created: 2026-12-28

Additive: users, matches and predictions are not touched, and no stored value changes.

Spells already keep the origin of their statement (evidence, revision 0006). Positions, opening dates,
names, capacities and the grounds of single matches now do too: a reference, only an import from
Wikipedia, or none. NULL means that there is no such value, or that nobody has looked yet: the next
import of the same snapshot fills it in. What a value may be used for is decided in
app/canonical/eligibility.py.

downgrade() drops the columns with their data. Disposable databases only.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007_statement_origin"
down_revision: str | None = "0006_managers_venues"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = (
    ("venue_details", "position_evidence"),
    ("venue_details", "opened_evidence"),
    ("venue_names", "evidence"),
    ("venue_capacities", "evidence"),
    ("fixture_venues", "evidence"),
)


def upgrade() -> None:
    for table, column in COLUMNS:
        op.execute(
            f"ALTER TABLE {table} ADD COLUMN {column} TEXT CONSTRAINT {table}_{column}_check "
            f"CHECK ({column} IN ('referenced', 'wikipedia', 'none'))"
        )


def downgrade() -> None:
    # Destructive: the columns with their data. Disposable databases only.
    for table, column in COLUMNS:
        op.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
