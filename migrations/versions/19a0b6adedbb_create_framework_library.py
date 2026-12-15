
"""create framework library

Revision ID: 19a0b6adedbb
Revises: 3367a47ec117
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "19a0b6adedbb"
down_revision: Union[str, Sequence[str], None] = "3367a47ec117"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "frameworks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("framework_code", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("framework_type", sa.String(length=50), nullable=False),
        sa.Column("issuing_authority", sa.String(length=200), nullable=True),
        sa.Column("official_website", sa.String(length=500), nullable=True),
        sa.Column("is_custom", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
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
            ["created_by"],
            ["users.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "framework_code",
            name="uq_framework_code",
        ),
    )

    op.create_index(
        op.f("ix_frameworks_framework_code"),
        "frameworks",
        ["framework_code"],
        unique=False,
    )
    op.create_index(
        op.f("ix_frameworks_id"),
        "frameworks",
        ["id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_frameworks_name"),
        "frameworks",
        ["name"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_frameworks_name"),
        table_name="frameworks",
    )
    op.drop_index(
        op.f("ix_frameworks_id"),
        table_name="frameworks",
    )
    op.drop_index(
        op.f("ix_frameworks_framework_code"),
        table_name="frameworks",
    )
    op.drop_table("frameworks")
