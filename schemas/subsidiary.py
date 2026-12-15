
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


class SubsidiaryCreate(BaseModel):
    subsidiary_code: str = Field(min_length=2, max_length=40)
    name: str = Field(min_length=2, max_length=200)
    region_id: int = Field(gt=0)
    industry: str | None = Field(default=None, max_length=150)
    website: HttpUrl | None = None
    description: str | None = None

    @field_validator("subsidiary_code")
    @classmethod
    def normalize_code(cls, value: str) -> str:
        return value.strip().upper().replace(" ", "_")

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return value.strip()


class SubsidiaryUpdate(BaseModel):
    subsidiary_code: str | None = Field(default=None, min_length=2, max_length=40)
    name: str | None = Field(default=None, min_length=2, max_length=200)
    region_id: int | None = Field(default=None, gt=0)
    industry: str | None = Field(default=None, max_length=150)
    website: HttpUrl | None = None
    description: str | None = None

    @field_validator("subsidiary_code")
    @classmethod
    def normalize_code(cls, value):
        if value is not None:
            return value.strip().upper().replace(" ", "_")
        return value

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value):
        if value is not None:
            return value.strip()
        return value


class SubsidiaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organization_id: int
    region_id: int
    subsidiary_code: str
    name: str
    industry: str | None
    website: str | None
    description: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
