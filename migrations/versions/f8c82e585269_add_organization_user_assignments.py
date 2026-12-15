
"""add organization user assignments

Revision ID: f8c82e585269
Revises: 3aec55988a9a
Create Date: 2026-12-12 00:52:57.638918

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f8c82e585269"
down_revision: Union[str, Sequence[str], None] = "3aec55988a9a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create organisation user assignments."""

    op.create_table(
        "organization_user_assignments",

        sa.Column(
            "id",
            sa.Integer(),
            nullable=False,
        ),

        sa.Column(
            "user_id",
            sa.Integer(),
            nullable=False,
        ),

        sa.Column(
            "organization_id",
            sa.Integer(),
            nullable=False,
        ),

        sa.Column(
            "assigned_by",
            sa.Integer(),
            nullable=True,
        ),

        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
        ),

        sa.Column(
            "assigned_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),

        sa.ForeignKeyConstraint(
            ["assigned_by"],
            ["users.id"],
            ondelete="SET NULL",
        ),

        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            ondelete="CASCADE",
        ),

        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),

        sa.PrimaryKeyConstraint("id"),

        sa.UniqueConstraint(
            "user_id",
            "organization_id",
            name="uq_organization_user_assignment",
        ),
    )

    op.create_index(
        "ix_org_user_assignments_org_active",
        "organization_user_assignments",
        ["organization_id", "is_active"],
        unique=False,
    )

    op.create_index(
        "ix_org_user_assignments_user_active",
        "organization_user_assignments",
        ["user_id", "is_active"],
        unique=False,
    )

    op.create_index(
        "ix_organization_user_assignments_id",
        "organization_user_assignments",
        ["id"],
        unique=False,
    )


def downgrade() -> None:
    """Remove organisation user assignments."""

    op.drop_index(
        "ix_organization_user_assignments_id",
        table_name="organization_user_assignments",
    )

    op.drop_index(
        "ix_org_user_assignments_user_active",
        table_name="organization_user_assignments",
    )

    op.drop_index(
        "ix_org_user_assignments_org_active",
        table_name="organization_user_assignments",
    )

    op.drop_table("organization_user_assignments")
