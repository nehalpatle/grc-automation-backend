
from pydantic import BaseModel, ConfigDict, Field, HttpUrl
from typing import Optional


class FrameworkBase(BaseModel):
    organization_id: Optional[int] = Field(default=None, gt=0)

    framework_code: str = Field(
        min_length=1,
        max_length=50
    )

    name: str = Field(
        min_length=1,
        max_length=200
    )

    description: Optional[str] = None

    framework_type: str = Field(
        default="standard",
        min_length=1,
        max_length=50
    )

    issuing_authority: Optional[str] = Field(
        default=None,
        max_length=200
    )

    official_website: Optional[HttpUrl] = None

    is_custom: bool = False


class FrameworkCreate(FrameworkBase):
    pass


class FrameworkUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: Optional[int] = Field(
        default=None,
        gt=0
    )

    framework_code: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=50
    )

    name: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=200
    )

    description: Optional[str] = None

    framework_type: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=50
    )

    issuing_authority: Optional[str] = Field(
        default=None,
        max_length=200
    )

    official_website: Optional[HttpUrl] = None

    is_custom: Optional[bool] = None

    is_active: Optional[bool] = None


class FrameworkResponse(FrameworkBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    is_active: bool
