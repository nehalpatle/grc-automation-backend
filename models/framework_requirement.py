
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    Boolean,
    JSON,
    DateTime,
    ForeignKey,
    Index,
    func,
)

from database import Base


class FrameworkRequirement(Base):
    __tablename__ = "framework_requirements"

    __table_args__ = (
        Index(
            "ix_framework_requirements_version",
            "framework_version_id",
        ),
        Index(
            "ix_framework_requirements_category",
            "category_id",
        ),
        Index(
            "ix_framework_requirements_status",
            "validation_status",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    framework_version_id = Column(
        Integer,
        ForeignKey("framework_versions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    category_id = Column(
        Integer,
        ForeignKey("framework_categories.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    original_reference = Column(String(150), nullable=True)

    title = Column(String(500), nullable=False)

    statement = Column(Text, nullable=False)

    rule_text = Column(Text, nullable=True)

    operation_text = Column(Text, nullable=True)

    description = Column(Text, nullable=True)

    implementation_guidance = Column(Text, nullable=True)

    source_evidence_excerpt = Column(Text, nullable=True)

    # Preserves source-specific spreadsheet columns.
    custom_attributes = Column(
        JSON,
        nullable=False,
        default=dict,
    )

    requirement_type = Column(
        String(100),
        nullable=False,
        default="general",
    )

    criticality = Column(
        String(30),
        nullable=False,
        default="medium",
    )

    applicability = Column(Text, nullable=True)

    source_document_name = Column(String(500), nullable=True)

    source_page = Column(Integer, nullable=True)

    source_clause = Column(String(150), nullable=True)

    source_url = Column(String(1000), nullable=True)

    extraction_method = Column(
        String(30),
        nullable=False,
        default="manual",
    )

    validation_status = Column(
        String(30),
        nullable=False,
        default="draft",
    )

    # Corrected: Boolean only, no JSON type here.
    is_active = Column(
        Boolean,
        nullable=False,
        default=True,
    )

    created_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    validated_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    validated_at = Column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
