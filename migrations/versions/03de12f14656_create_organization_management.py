
"""create organization management

Revision ID: 03de12f14656
Revises: fa72ae754898
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "03de12f14656"
down_revision: Union[str, Sequence[str], None] = "fa72ae754898"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_code", sa.String(30), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("industry", sa.String(150), nullable=False),
        sa.Column("guidelines", sa.Text(), nullable=True),
        sa.Column("website", sa.String(500), nullable=True),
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
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_index(
        "ix_organizations_id",
        "organizations",
        ["id"],
        unique=False,
    )

    op.create_index(
        "ix_organizations_name",
        "organizations",
        ["name"],
        unique=False,
    )

    op.create_index(
        "ix_organizations_organization_code",
        "organizations",
        ["organization_code"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_organizations_organization_code",
        table_name="organizations",
    )

    op.drop_index(
        "ix_organizations_name",
        table_name="organizations",
    )

    op.drop_index(
        "ix_organizations_id",
        table_name="organizations",
    )

    op.drop_table("organizations")
