"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Created: ${create_date}

Hand-written and reviewed (no autogenerate). Each revision runs inside the caller's single
transaction under the migration lock: write plain SQL with op.execute, keep it safe for the
data already stored, and describe in the docstring what happens to existing rows. Once a
revision has been merged into develop, never edit it: add a new revision instead.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "${up_revision}"
down_revision: str | None = ${'"%s"' % down_revision if down_revision else None}
branch_labels: str | Sequence[str] | None = ${repr(branch_labels)}
depends_on: str | Sequence[str] | None = ${repr(depends_on)}


def upgrade() -> None:
    ${upgrades if upgrades else "raise NotImplementedError"}


def downgrade() -> None:
    ${downgrades if downgrades else "raise NotImplementedError"}
