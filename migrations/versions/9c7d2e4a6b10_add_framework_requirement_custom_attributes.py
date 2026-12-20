"""Preserve arbitrary source columns on framework requirements."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "9c7d2e4a6b10"
down_revision = "8f4b2a1c9d30"
branch_labels = None
depends_on = None

def upgrade():
    columns = {column["name"] for column in inspect(op.get_bind()).get_columns("framework_requirements")}
    if "custom_attributes" not in columns:
        op.add_column("framework_requirements", sa.Column("custom_attributes", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))

def downgrade():
    columns = {column["name"] for column in inspect(op.get_bind()).get_columns("framework_requirements")}
    if "custom_attributes" in columns:
        op.drop_column("framework_requirements", "custom_attributes")
