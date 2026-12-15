
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    Boolean,
    DateTime,
    ForeignKey,
    UniqueConstraint,
    func,
)

from database import Base


class RegionalMandatoryControl(Base):
    __tablename__ = "regional_mandatory_controls"

    __table_args__ = (
        UniqueConstraint(
            "regional_control_set_version_id",
            "control_code",
            name="uq_regional_mandatory_control_code",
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

    control_code = Column(String(100), nullable=False)

    title = Column(String(500), nullable=False)

    description = Column(Text, nullable=False)

    regulatory_source = Column(String(500), nullable=True)

    source_reference = Column(String(500), nullable=True)

    applicability_justification = Column(Text, nullable=False)

    priority = Column(
        String(30),
        nullable=False,
        default="high",
    )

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
