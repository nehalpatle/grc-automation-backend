
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    DateTime,
    ForeignKey,
    JSON,
    Index,
    func,
)

from database import Base


class FrameworkRequirementAudit(Base):
    __tablename__ = "framework_requirement_audits"

    __table_args__ = (
        Index(
            "ix_framework_requirement_audits_requirement",
            "requirement_id",
        ),
        Index(
            "ix_framework_requirement_audits_action",
            "action",
        ),
        Index(
            "ix_framework_requirement_audits_performed_at",
            "performed_at",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    requirement_id = Column(
        Integer,
        ForeignKey("framework_requirements.id", ondelete="CASCADE"),
        nullable=False,
    )

    action = Column(
        String(50),
        nullable=False,
    )

    previous_values = Column(JSON, nullable=True)

    new_values = Column(JSON, nullable=True)

    comments = Column(Text, nullable=True)

    performed_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    performed_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
