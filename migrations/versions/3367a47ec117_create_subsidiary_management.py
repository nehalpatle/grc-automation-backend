
"""create subsidiary management

Revision ID: 3367a47ec117
Revises: 3935184c5d80
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "3367a47ec117"
down_revision: Union[str, Sequence[str], None] = "3935184c5d80"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "subsidiaries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("region_id", sa.Integer(), nullable=False),
        sa.Column("subsidiary_code", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("industry", sa.String(length=150), nullable=True),
        sa.Column("website", sa.String(length=500), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["region_id"],
            ["organization_regions.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id",
            "subsidiary_code",
            name="uq_subsidiary_org_code",
        ),
    )

    op.create_index(
        op.f("ix_subsidiaries_id"),
        "subsidiaries",
        ["id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subsidiaries_name"),
        "subsidiaries",
        ["name"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subsidiaries_organization_id"),
        "subsidiaries",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subsidiaries_region_id"),
        "subsidiaries",
        ["region_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_subsidiaries_region_id"),
        table_name="subsidiaries",
    )
    op.drop_index(
        op.f("ix_subsidiaries_organization_id"),
        table_name="subsidiaries",
    )
    op.drop_index(
        op.f("ix_subsidiaries_name"),
        table_name="subsidiaries",
    )
    op.drop_index(
        op.f("ix_subsidiaries_id"),
        table_name="subsidiaries",
    )
    op.drop_table("subsidiaries")
