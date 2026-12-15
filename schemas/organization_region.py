
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator


class OrganizationRegionCreate(BaseModel):
    region_code: str = Field(min_length=2, max_length=30)
    region_name: str = Field(min_length=2, max_length=100)

    @field_validator("region_code")
    @classmethod
    def normalize_region_code(cls, value: str) -> str:
        return value.strip().upper().replace(" ", "_")

    @field_validator("region_name")
    @classmethod
    def normalize_region_name(cls, value: str) -> str:
        return value.strip()


class OrganizationRegionUpdate(BaseModel):
    region_code: str | None = Field(
        default=None, min_length=2, max_length=30
    )
    region_name: str | None = Field(
        default=None, min_length=2, max_length=100
    )

    @field_validator("region_code")
    @classmethod
    def normalize_region_code(cls, value):
        if value is not None:
            return value.strip().upper().replace(" ", "_")
        return value

    @field_validator("region_name")
    @classmethod
    def normalize_region_name(cls, value):
        if value is not None:
            return value.strip()
        return value


class OrganizationRegionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organization_id: int
    region_code: str
    region_name: str
    is_active: bool
    created_at: datetime
    updated_at: datetime
