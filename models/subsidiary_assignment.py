from sqlalchemy import (
    Column, Integer, Boolean, DateTime, ForeignKey,
    UniqueConstraint, Index, func, String, Text
)
from database import Base


class SubsidiaryUserAssignment(Base):
    __tablename__ = "subsidiary_user_assignments"

    __table_args__ = (
        UniqueConstraint(
            "user_id", "subsidiary_id",
            name="uq_subsidiary_user_assignment"
        ),
        Index(
            "ix_sub_user_assignments_user_active",
            "user_id", "is_active"
        ),
        Index(
            "ix_sub_user_assignments_sub_active",
            "subsidiary_id", "is_active"
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False
    )
    subsidiary_id = Column(
        Integer, ForeignKey("subsidiaries.id", ondelete="CASCADE"),
        nullable=False
    )
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False, index=True
    )
    assigned_by = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True
    )
    is_active = Column(Boolean, nullable=False, default=True)
    assigned_at = Column(
        DateTime(timezone=True), server_default=func.now(),
        nullable=False
    )
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(),
        onupdate=func.now(), nullable=False
    )


class SubsidiaryAssignmentAudit(Base):
    __tablename__ = "subsidiary_assignment_audit"

    id = Column(Integer, primary_key=True, index=True)
    assignment_id = Column(
        Integer,
        ForeignKey(
            "subsidiary_user_assignments.id",
            ondelete="SET NULL"
        ),
        nullable=True
    )
    organization_id = Column(
        Integer, ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False, index=True
    )
    subsidiary_id = Column(
        Integer, ForeignKey("subsidiaries.id", ondelete="CASCADE"),
        nullable=False, index=True
    )
    assigned_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True
    )
    performed_by = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True
    )
    event_type = Column(String(30), nullable=False)
    details = Column(Text, nullable=True)
    created_at = Column(
        DateTime(timezone=True), server_default=func.now(),
        nullable=False
    )
