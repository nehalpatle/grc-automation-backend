"""add organization ownership to frameworks

Revision ID: 7b0e125d7f40
Revises: 92b2c0a313d9
Create Date: 2026-12-11 23:45:23.959173

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '7b0e125d7f40'
down_revision: Union[str, Sequence[str], None] = '92b2c0a313d9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Preserve ai_configuration and all existing framework records.

    op.add_column(
        "frameworks",
        sa.Column("organization_id", sa.Integer(), nullable=True),
    )

    op.drop_constraint(
        "uq_framework_code",
        "frameworks",
        type_="unique",
    )

    op.create_index(
        "ix_frameworks_organization_id",
        "frameworks",
        ["organization_id"],
        unique=False,
    )

    op.create_index(
        "uq_global_framework_code",
        "frameworks",
        ["framework_code"],
        unique=True,
        postgresql_where=sa.text("organization_id IS NULL"),
    )

    op.create_index(
        "uq_org_framework_code",
        "frameworks",
        ["organization_id", "framework_code"],
        unique=True,
        postgresql_where=sa.text("organization_id IS NOT NULL"),
    )

    op.create_foreign_key(
        "fk_frameworks_organization_id_organizations",
        "frameworks",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_frameworks_organization_id_organizations",
        "frameworks",
        type_="foreignkey",
    )

    op.drop_index(
        "uq_org_framework_code",
        table_name="frameworks",
    )

    op.drop_index(
        "uq_global_framework_code",
        table_name="frameworks",
    )

    op.drop_index(
        "ix_frameworks_organization_id",
        table_name="frameworks",
    )

    op.create_unique_constraint(
        "uq_framework_code",
        "frameworks",
        ["framework_code"],
    )

    op.drop_column("frameworks", "organization_id")
