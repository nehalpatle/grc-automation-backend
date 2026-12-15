
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    Boolean,
    DateTime,
    ForeignKey,
    UniqueConstraint,
    Index,
    func,
)

from database import Base


class RegionalControl(Base):
    __tablename__ = "regional_controls"

    __table_args__ = (
        UniqueConstraint(
            "regional_control_set_version_id",
            "framework_requirement_id",
            name="uq_regional_control_version_requirement",
        ),
        UniqueConstraint(
            "source_recommendation_id",
            name="uq_regional_control_source_recommendation",
        ),
        Index(
            "ix_regional_controls_category",
            "category_name",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    regional_control_set_version_id = Column(
        Integer,
        ForeignKey(
            "regional_control_set_versions.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    framework_requirement_id = Column(
        Integer,
        ForeignKey(
            "framework_requirements.id",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )

    source_recommendation_id = Column(
        Integer,
        ForeignKey(
            "control_recommendations.id",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )

    control_code = Column(String(100), nullable=True)

    category_name = Column(String(200), nullable=True)

    control_title = Column(String(500), nullable=False)

    control_description = Column(Text, nullable=True)

    applicability_justification = Column(Text, nullable=True)

    priority = Column(
        String(30),
        nullable=False,
        default="medium",
    )

    is_mandatory = Column(
        Boolean,
        nullable=False,
        default=False,
    )

    selection_source = Column(
        String(30),
        nullable=False,
        default="manual",
    )

    display_order = Column(Integer, nullable=False, default=0)

    is_active = Column(Boolean, nullable=False, default=True)

    created_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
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


