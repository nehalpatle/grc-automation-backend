
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    industry: str = Field(min_length=2, max_length=150)
    guidelines: str | None = None
    website: HttpUrl | None = None
    description: str | None = None


class OrganizationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    industry: str | None = Field(default=None, min_length=2, max_length=150)
    guidelines: str | None = None
    website: HttpUrl | None = None
    description: str | None = None


class OrganizationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organization_code: str
    name: str
    industry: str
    guidelines: str | None
    website: str | None
    description: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
