
"""create organization regions

Revision ID: 3935184c5d80
Revises: 03de12f14656
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "3935184c5d80"
down_revision: Union[str, Sequence[str], None] = "03de12f14656"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "organization_regions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("region_code", sa.String(30), nullable=False),
        sa.Column("region_name", sa.String(100), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id",
            "region_code",
            name="uq_organization_region_code",
        ),
    )

    op.create_index(
        "ix_organization_regions_id",
        "organization_regions",
        ["id"],
        unique=False,
    )

    op.create_index(
        "ix_organization_regions_organization_id",
        "organization_regions",
        ["organization_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_organization_regions_organization_id",
        table_name="organization_regions",
    )

    op.drop_index(
        "ix_organization_regions_id",
        table_name="organization_regions",
    )

    op.drop_table("organization_regions")
