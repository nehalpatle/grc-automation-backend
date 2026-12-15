
from datetime import date, datetime
from pydantic import BaseModel, ConfigDict, Field, model_validator


class AssessmentCreate(BaseModel):
    organization_id: int = Field(gt=0)
    assessment_name: str = Field(min_length=1, max_length=200)
    description: str | None = None

    subsidiary_id: int | None = Field(default=None, gt=0)
    region_id: int | None = Field(default=None, gt=0)
    framework_version_id: int = Field(gt=0)

    period_start_date: date | None = None
    period_end_date: date | None = None
    due_date: date | None = None

    assigned_analyst_id: int | None = Field(default=None, gt=0)
    assigned_reviewer_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_assessment(self):
        if not self.assessment_name.strip():
            raise ValueError("Assessment name cannot be empty.")

        if (
            self.period_start_date
            and self.period_end_date
            and self.period_end_date < self.period_start_date
        ):
            raise ValueError("Period end date cannot be before start date.")

        if (
            self.assigned_analyst_id is not None
            and self.assigned_reviewer_id is not None
            and self.assigned_analyst_id == self.assigned_reviewer_id
        ):
            raise ValueError(
                "The assigned analyst and reviewer must be different users."
            )

        return self


class AssessmentUpdate(BaseModel):
    assessment_name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None

    subsidiary_id: int | None = Field(default=None, gt=0)
    region_id: int | None = Field(default=None, gt=0)

    period_start_date: date | None = None
    period_end_date: date | None = None
    due_date: date | None = None

    assigned_analyst_id: int | None = Field(default=None, gt=0)
    assigned_reviewer_id: int | None = Field(default=None, gt=0)

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validate_assessment(self):
        if self.assessment_name is not None and not self.assessment_name.strip():
            raise ValueError("Assessment name cannot be empty.")

        if (
            self.period_start_date
            and self.period_end_date
            and self.period_end_date < self.period_start_date
        ):
            raise ValueError("Period end date cannot be before start date.")

        if (
            self.assigned_analyst_id is not None
            and self.assigned_reviewer_id is not None
            and self.assigned_analyst_id == self.assigned_reviewer_id
        ):
            raise ValueError(
                "The assigned analyst and reviewer must be different users."
            )

        return self


class AssessmentStatusUpdate(BaseModel):
    status: str = Field(min_length=1, max_length=40)


class AssessmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organization_id: int
    assessment_code: str
    assessment_name: str
    description: str | None

    subsidiary_id: int | None
    region_id: int | None
    framework_version_id: int

    period_start_date: date | None
    period_end_date: date | None
    due_date: date | None

    status: str

    assigned_analyst_id: int | None
    assigned_reviewer_id: int | None
    created_by: int | None

    submitted_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime

