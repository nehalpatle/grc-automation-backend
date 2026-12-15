
"""Baseline existing database.

The ai_configuration table already exists.
This migration only establishes Alembic version tracking.
"""

from alembic import op

# Revision identifiers
revision = "ef97eaeadf52"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing database tables are intentionally preserved.
    pass


def downgrade() -> None:
    # Baseline downgrade must not delete existing application tables.
    pass
