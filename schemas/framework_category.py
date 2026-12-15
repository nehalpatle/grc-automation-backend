
from pydantic import BaseModel, ConfigDict, Field, field_validator


class FrameworkCategoryCreate(BaseModel):
    parent_category_id: int | None = Field(default=None, gt=0)
    category_code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    display_order: int = Field(default=0, ge=0)

    @field_validator("category_code")
    @classmethod
    def normalize_code(cls, value):
        return value.strip().upper().replace(" ", "_")

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value):
        return value.strip()


class FrameworkCategoryUpdate(BaseModel):
    parent_category_id: int | None = Field(default=None, gt=0)
    name: str | None = Field(default=None, max_length=200)
    description: str | None = None
    display_order: int | None = Field(default=None, ge=0)

    model_config = ConfigDict(extra="forbid")


class FrameworkCategoryStatusUpdate(BaseModel):
    is_active: bool


class FrameworkCategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    framework_version_id: int
    parent_category_id: int | None
    category_code: str
    name: str
    description: str | None
    display_order: int
    is_active: bool
