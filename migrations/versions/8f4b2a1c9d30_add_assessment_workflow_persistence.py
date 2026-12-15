"""Add persistent assessment control scope and workflow history."""
from alembic import op
import sqlalchemy as sa

revision = "8f4b2a1c9d30"
down_revision = "d7f4c2a91e60"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "assessment_evidence_files",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("assessment_id", sa.Integer(), sa.ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("file_name", sa.String(length=500), nullable=False),
        sa.Column("content_type", sa.String(length=200), nullable=True),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("stage", sa.String(length=50), nullable=False, server_default="evidence_upload"),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("uploaded_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("assessment_id", "sha256", name="uq_assessment_evidence_hash"),
    )
    op.create_index("ix_assessment_evidence_files_assessment_id", "assessment_evidence_files", ["assessment_id"])
    op.create_table(
        "assessment_workflows",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("assessment_id", sa.Integer(), sa.ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("scope_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("controls", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("control_changes", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("evidence_records", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("evaluation_runs", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("improvement_plans", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade():
    op.drop_table("assessment_workflows")
    op.drop_index("ix_assessment_evidence_files_assessment_id", table_name="assessment_evidence_files")
    op.drop_table("assessment_evidence_files")
