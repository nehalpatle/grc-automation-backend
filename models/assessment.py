
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    Date,
    DateTime,
    ForeignKey,
    UniqueConstraint,
    Index,
    func,
)

from database import Base


class Assessment(Base):
    __tablename__ = "assessments"

    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "assessment_code",
            name="uq_assessment_org_code",
        ),
        Index(
            "ix_assessments_org_status",
            "organization_id",
            "status",
        ),
        Index(
            "ix_assessments_analyst_status",
            "assigned_analyst_id",
            "status",
        ),
        Index(
            "ix_assessments_reviewer_status",
            "assigned_reviewer_id",
            "status",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    # Assessment identification
    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    assessment_code = Column(String(80), nullable=False)
    assessment_name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)

    # Assessment scope
    subsidiary_id = Column(
        Integer,
        ForeignKey("subsidiaries.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    region_id = Column(
        Integer,
        ForeignKey("organization_regions.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    framework_version_id = Column(
        Integer,
        ForeignKey("framework_versions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    # Assessment period
    period_start_date = Column(Date, nullable=True)
    period_end_date = Column(Date, nullable=True)
    due_date = Column(Date, nullable=True)

    # Workflow
    status = Column(
        String(40),
        nullable=False,
        default="draft",
        index=True,
    )

    # Assigned personnel
    assigned_analyst_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    assigned_reviewer_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Record ownership
    created_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Workflow timestamps
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Record timestamps
    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
