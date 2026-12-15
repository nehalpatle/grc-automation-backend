"""add organization AI configurations

Revision ID: 9a9b6e1f5156
Revises: 5b5229bfa5bc
Create Date: 2026-12-13

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '9a9b6e1f5156'
down_revision: Union[str, Sequence[str], None] = '5b5229bfa5bc'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'organization_ai_configurations',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column(
            'organization_id',
            sa.Integer(),
            sa.ForeignKey('organizations.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column('provider', sa.String(length=30), nullable=False),
        sa.Column('model', sa.String(length=120), nullable=False),
        sa.Column(
            'updated_at',
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            'organization_id',
            name='uq_organization_ai_configurations_organization_id',
        ),
    )


def downgrade() -> None:
    op.drop_table('organization_ai_configurations')
