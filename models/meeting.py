import json
from sqlalchemy import (
    Column, Integer, String, Text, DateTime, Date, ForeignKey, Index, func
)
from database import Base


class Meeting(Base):
    __tablename__ = "meetings"

    __table_args__ = (
        Index("ix_meetings_org_datetime", "organization_id", "meeting_datetime"),
        Index("ix_meetings_status_datetime", "status", "meeting_datetime"),
    )

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(Integer, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    assessment_id = Column(Integer, ForeignKey("assessments.id", ondelete="SET NULL"), nullable=True, index=True)
    subsidiary_id = Column(Integer, ForeignKey("subsidiaries.id", ondelete="SET NULL"), nullable=True, index=True)
    title = Column(String(240), nullable=False)
    meeting_type = Column(String(60), nullable=False, default="feedback")
    purpose = Column(Text, nullable=True)
    agenda = Column(Text, nullable=True)
    meeting_datetime = Column(DateTime(timezone=True), nullable=False)
    duration_minutes = Column(Integer, nullable=False, default=60)
    timezone_name = Column(String(80), nullable=False, default="Asia/Kolkata")
    meeting_link = Column(Text, nullable=True)
    location = Column(String(240), nullable=True)
    participants_json = Column(Text, nullable=False, default="[]")
    status = Column(String(30), nullable=False, default="scheduled", index=True)
    minutes = Column(Text, nullable=True)
    feedback = Column(Text, nullable=True)
    decisions = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class MeetingActionItem(Base):
    __tablename__ = "meeting_action_items"

    __table_args__ = (
        Index("ix_meeting_action_items_due_status", "due_date", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    meeting_id = Column(Integer, ForeignKey("meetings.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(240), nullable=False)
    description = Column(Text, nullable=True)
    assigned_to = Column(String(180), nullable=True)
    due_date = Column(Date, nullable=True)
    status = Column(String(30), nullable=False, default="open", index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
