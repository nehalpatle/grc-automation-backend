from datetime import date, datetime
from typing import Literal
from pydantic import BaseModel, Field, ConfigDict


class MeetingActionItemInput(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    description: str | None = None
    assigned_to: str | None = Field(default=None, max_length=180)
    due_date: date | None = None
    status: Literal["open", "in_progress", "completed"] = "open"


class MeetingCreate(BaseModel):
    organization_id: int
    assessment_id: int | None = None
    subsidiary_id: int | None = None
    title: str = Field(min_length=1, max_length=240)
    meeting_type: str = Field(default="feedback", max_length=60)
    purpose: str | None = None
    agenda: str | None = None
    meeting_datetime: datetime
    duration_minutes: int = Field(default=60, ge=15, le=720)
    timezone_name: str = Field(default="Asia/Kolkata", max_length=80)
    meeting_link: str | None = None
    location: str | None = Field(default=None, max_length=240)
    participants: list[str] = Field(default_factory=list)
    status: Literal["scheduled", "completed", "cancelled"] = "scheduled"
    minutes: str | None = None
    feedback: str | None = None
    decisions: str | None = None
    action_items: list[MeetingActionItemInput] = Field(default_factory=list)


class MeetingUpdate(BaseModel):
    assessment_id: int | None = None
    title: str | None = Field(default=None, min_length=1, max_length=240)
    meeting_type: str | None = Field(default=None, max_length=60)
    purpose: str | None = None
    agenda: str | None = None
    meeting_datetime: datetime | None = None
    duration_minutes: int | None = Field(default=None, ge=15, le=720)
    timezone_name: str | None = Field(default=None, max_length=80)
    meeting_link: str | None = None
    location: str | None = Field(default=None, max_length=240)
    participants: list[str] | None = None
    status: Literal["scheduled", "completed", "cancelled"] | None = None
    minutes: str | None = None
    feedback: str | None = None
    decisions: str | None = None


class MeetingActionItemUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = None
    assigned_to: str | None = Field(default=None, max_length=180)
    due_date: date | None = None
    status: Literal["open", "in_progress", "completed"] | None = None
