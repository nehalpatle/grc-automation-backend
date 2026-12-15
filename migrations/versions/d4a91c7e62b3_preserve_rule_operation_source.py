"""Preserve separate framework rule, operation and source excerpt fields."""

from alembic import op
import sqlalchemy as sa

revision = "d4a91c7e62b3"
down_revision = "c2d8a7f41b90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("framework_requirements", sa.Column("rule_text", sa.Text(), nullable=True))
    op.add_column("framework_requirements", sa.Column("operation_text", sa.Text(), nullable=True))
    op.add_column("framework_requirements", sa.Column("source_evidence_excerpt", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("framework_requirements", "source_evidence_excerpt")
    op.drop_column("framework_requirements", "operation_text")
    op.drop_column("framework_requirements", "rule_text")
