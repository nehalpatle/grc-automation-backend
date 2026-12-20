
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class FrameworkRequirementCreate(BaseModel):
    category_id: int | None = Field(default=None, gt=0)
    original_reference: str | None = Field(default=None, max_length=150)
    title: str = Field(min_length=1, max_length=500)
    statement: str = Field(min_length=1)
    rule_text: str | None = None
    operation_text: str | None = None
    description: str | None = None
    implementation_guidance: str | None = None
    source_evidence_excerpt: str | None = None
    custom_attributes: dict = Field(default_factory=dict)

    requirement_type: str = Field(
        default="general",
        max_length=100,
    )

    criticality: Literal["critical", "high", "medium", "low"] = "medium"

    applicability: str | None = None

    source_document_name: str | None = Field(
        default=None,
        max_length=500,
    )

    source_page: int | None = Field(default=None, gt=0)
    source_clause: str | None = Field(default=None, max_length=150)
    source_url: str | None = Field(default=None, max_length=1000)

    @field_validator("title", "statement")
    @classmethod
    def validate_required_text(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("This field cannot be empty.")
        return value

    @field_validator("requirement_type")
    @classmethod
    def normalize_type(cls, value):
        return value.strip().lower()


class FrameworkRequirementUpdate(BaseModel):
    category_id: int | None = Field(default=None, gt=0)
    original_reference: str | None = Field(default=None, max_length=150)
    title: str | None = Field(default=None, max_length=500)
    statement: str | None = None
    rule_text: str | None = None
    operation_text: str | None = None
    description: str | None = None
    implementation_guidance: str | None = None
    source_evidence_excerpt: str | None = None
    custom_attributes: dict | None = None
    requirement_type: str | None = Field(default=None, max_length=100)
    criticality: Literal["critical", "high", "medium", "low"] | None = None
    applicability: str | None = None
    source_document_name: str | None = Field(default=None, max_length=500)
    source_page: int | None = Field(default=None, gt=0)
    source_clause: str | None = Field(default=None, max_length=150)
    source_url: str | None = Field(default=None, max_length=1000)

    model_config = ConfigDict(extra="forbid")



class FrameworkRequirementValidation(BaseModel):
    validation_status: Literal["approved", "rejected"]
    comments: str | None = Field(default=None, max_length=2000)

    @field_validator("comments")
    @classmethod
    def clean_comments(cls, value):
        if value is not None:
            value = value.strip()
            return value or None
        return value


class FrameworkRequirementStatusUpdate(BaseModel):
    is_active: bool


class FrameworkRequirementResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    framework_version_id: int
    category_id: int | None
    original_reference: str | None
    title: str
    statement: str
    rule_text: str | None
    operation_text: str | None
    description: str | None
    implementation_guidance: str | None
    source_evidence_excerpt: str | None
    custom_attributes: dict
    requirement_type: str
    criticality: str
    applicability: str | None
    source_document_name: str | None
    source_page: int | None
    source_clause: str | None
    source_url: str | None
    extraction_method: str
    validation_status: str
    is_active: bool
    created_by: int | None
    validated_by: int | None
    validated_at: datetime | None
    created_at: datetime
    updated_at: datetime
