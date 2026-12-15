from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, LargeBinary, UniqueConstraint, func
from database import Base


class AssessmentEvidenceFile(Base):
    __tablename__ = "assessment_evidence_files"
    __table_args__ = (
        UniqueConstraint("assessment_id", "sha256", name="uq_assessment_evidence_hash"),
    )

    id = Column(Integer, primary_key=True, index=True)
    assessment_id = Column(Integer, ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False, index=True)
    file_name = Column(String(500), nullable=False)
    content_type = Column(String(200), nullable=True)
    file_size = Column(Integer, nullable=False)
    sha256 = Column(String(64), nullable=False)
    stage = Column(String(50), nullable=False, default="evidence_upload")
    content = Column(LargeBinary, nullable=False)
    uploaded_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
