from sqlalchemy import Column, Integer, DateTime, ForeignKey, JSON, func
from database import Base


class AssessmentWorkflow(Base):
    """Persistent assessment-specific control scope and workflow history."""
    __tablename__ = "assessment_workflows"

    id = Column(Integer, primary_key=True, index=True)
    assessment_id = Column(
        Integer,
        ForeignKey("assessments.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    scope_version = Column(Integer, nullable=False, default=1)
    controls = Column(JSON, nullable=False, default=list)
    control_changes = Column(JSON, nullable=False, default=list)
    evidence_records = Column(JSON, nullable=False, default=list)
    evaluation_runs = Column(JSON, nullable=False, default=list)
    improvement_plans = Column(JSON, nullable=False, default=list)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
