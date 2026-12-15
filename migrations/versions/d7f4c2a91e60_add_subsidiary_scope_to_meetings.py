"""Add subsidiary scope to meetings."""
from alembic import op
import sqlalchemy as sa

revision = "d7f4c2a91e60"
down_revision = "e7b4c1a92f60"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.add_column("meetings", sa.Column("subsidiary_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_meetings_subsidiary_id_subsidiaries", "meetings", "subsidiaries", ["subsidiary_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_meetings_subsidiary_id", "meetings", ["subsidiary_id"])

def downgrade() -> None:
    op.drop_index("ix_meetings_subsidiary_id", table_name="meetings")
    op.drop_constraint("fk_meetings_subsidiary_id_subsidiaries", "meetings", type_="foreignkey")
    op.drop_column("meetings", "subsidiary_id")
