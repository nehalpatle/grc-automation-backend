
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    DateTime,
    ForeignKey,
    Index,
    func,
)

from database import Base


class ControlRecommendation(Base):
    __tablename__ = "control_recommendations"

    __table_args__ = (
        Index(
            "ix_control_recommendations_status",
            "review_status",
        ),
        Index(
            "ix_control_recommendations_priority",
            "priority",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    subsidiary_id = Column(
        Integer,
        ForeignKey("subsidiaries.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    region_id = Column(
        Integer,
        ForeignKey("organization_regions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    regional_control_set_version_id = Column(
        Integer,
        ForeignKey(
            "regional_control_set_versions.id",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )

    control_code = Column(String(100), nullable=True)

    title = Column(String(500), nullable=False)

    description = Column(Text, nullable=False)

    applicability_justification = Column(Text, nullable=False)

    priority = Column(
        String(30),
        nullable=False,
    )

    regulatory_reference = Column(String(1000), nullable=True)

    source_url = Column(String(2000), nullable=True)

    source_publication = Column(String(500), nullable=True)

    ai_provider = Column(String(100), nullable=True)

    ai_model = Column(String(150), nullable=True)

    review_status = Column(
        String(30),
        nullable=False,
        default="pending",
    )

    analyst_comments = Column(Text, nullable=True)

    reviewed_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    reviewed_at = Column(DateTime(timezone=True), nullable=True)

    generated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
