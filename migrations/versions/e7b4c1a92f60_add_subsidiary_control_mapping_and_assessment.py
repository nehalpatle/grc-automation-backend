"""Add subsidiary-scoped regional sets and evaluation gap assessment.

Revision ID: e7b4c1a92f60
Revises: d4a91c7e62b3
"""
from alembic import op
import sqlalchemy as sa

revision = "e7b4c1a92f60"
down_revision = "d4a91c7e62b3"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("uq_regional_control_set_org_region", "regional_control_sets", type_="unique")
    op.add_column("regional_control_sets", sa.Column("subsidiary_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_regional_control_sets_subsidiary_id", "regional_control_sets", "subsidiaries",
        ["subsidiary_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index("ix_regional_control_sets_subsidiary_id", "regional_control_sets", ["subsidiary_id"])
    op.create_unique_constraint(
        "uq_regional_control_set_org_region_subsidiary",
        "regional_control_sets", ["organization_id", "region_id", "subsidiary_id"]
    )
    op.add_column("control_recommendations", sa.Column("subsidiary_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_control_recommendations_subsidiary_id", "control_recommendations", "subsidiaries",
        ["subsidiary_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index("ix_control_recommendations_subsidiary_id", "control_recommendations", ["subsidiary_id"])


def downgrade():
    op.drop_index("ix_control_recommendations_subsidiary_id", table_name="control_recommendations")
    op.drop_constraint("fk_control_recommendations_subsidiary_id", "control_recommendations", type_="foreignkey")
    op.drop_column("control_recommendations", "subsidiary_id")
    op.drop_constraint("uq_regional_control_set_org_region_subsidiary", "regional_control_sets", type_="unique")
    op.drop_index("ix_regional_control_sets_subsidiary_id", table_name="regional_control_sets")
    op.drop_constraint("fk_regional_control_sets_subsidiary_id", "regional_control_sets", type_="foreignkey")
    op.drop_column("regional_control_sets", "subsidiary_id")
    op.create_unique_constraint(
        "uq_regional_control_set_org_region",
        "regional_control_sets", ["organization_id", "region_id"]
    )
