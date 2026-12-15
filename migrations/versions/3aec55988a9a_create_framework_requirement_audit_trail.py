"""create framework requirement audit trail

Revision ID: 3aec55988a9a
Revises: 3c1934ef42db
Create Date: 2026-12-12 00:35:02.413816

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '3aec55988a9a'
down_revision: Union[str, Sequence[str], None] = '3c1934ef42db'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None



def upgrade() -> None:
    """Upgrade schema."""

    op.create_table(
        'framework_requirement_audits',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('requirement_id', sa.Integer(), nullable=False),
        sa.Column('action', sa.String(length=50), nullable=False),
        sa.Column('previous_values', sa.JSON(), nullable=True),
        sa.Column('new_values', sa.JSON(), nullable=True),
        sa.Column('comments', sa.Text(), nullable=True),
        sa.Column('performed_by', sa.Integer(), nullable=True),
        sa.Column(
            'performed_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ['performed_by'],
            ['users.id'],
            ondelete='SET NULL',
        ),
        sa.ForeignKeyConstraint(
            ['requirement_id'],
            ['framework_requirements.id'],
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
    )

    op.create_index(
        'ix_framework_requirement_audits_action',
        'framework_requirement_audits',
        ['action'],
        unique=False,
    )

    op.create_index(
        op.f('ix_framework_requirement_audits_id'),
        'framework_requirement_audits',
        ['id'],
        unique=False,
    )

    op.create_index(
        'ix_framework_requirement_audits_performed_at',
        'framework_requirement_audits',
        ['performed_at'],
        unique=False,
    )

    op.create_index(
        'ix_framework_requirement_audits_requirement',
        'framework_requirement_audits',
        ['requirement_id'],
        unique=False,
    )




def downgrade() -> None:
    """Downgrade schema."""

    op.drop_index(
        'ix_framework_requirement_audits_requirement',
        table_name='framework_requirement_audits',
    )

    op.drop_index(
        'ix_framework_requirement_audits_performed_at',
        table_name='framework_requirement_audits',
    )

    op.drop_index(
        op.f('ix_framework_requirement_audits_id'),
        table_name='framework_requirement_audits',
    )

    op.drop_index(
        'ix_framework_requirement_audits_action',
        table_name='framework_requirement_audits',
    )

    op.drop_table('framework_requirement_audits')
