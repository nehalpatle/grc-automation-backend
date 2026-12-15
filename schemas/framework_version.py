
from datetime import date
from pydantic import BaseModel, ConfigDict, Field, model_validator


class FrameworkVersionCreate(BaseModel):
    version_code: str = Field(min_length=1, max_length=80)
    version_name: str | None = Field(default=None, max_length=200)
    publication_date: date | None = None
    effective_date: date | None = None
    retirement_date: date | None = None
    description: str | None = None
    is_current: bool = False

    @model_validator(mode="after")
    def validate_dates(self):
        if (
            self.effective_date
            and self.retirement_date
            and self.retirement_date < self.effective_date
        ):
            raise ValueError("Retirement date cannot precede effective date.")
        self.version_code = self.version_code.strip()
        return self


class FrameworkVersionUpdate(BaseModel):
    version_name: str | None = Field(default=None, max_length=200)
    publication_date: date | None = None
    effective_date: date | None = None
    retirement_date: date | None = None
    description: str | None = None
    is_current: bool | None = None

    model_config = ConfigDict(extra="forbid")


class FrameworkVersionStatusUpdate(BaseModel):
    is_active: bool


class FrameworkVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    framework_id: int
    version_code: str
    version_name: str | None
    publication_date: date | None
    effective_date: date | None
    retirement_date: date | None
    description: str | None
    is_current: bool
    is_active: bool
    created_by: int | None
    created_at: object
    updated_at: object
