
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


class RegionalControlSet(Base):
    __tablename__ = "regional_control_sets"

    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "region_id",
            "subsidiary_id",
            name="uq_regional_control_set_org_region_subsidiary",
        ),
        Index(
            "ix_regional_control_sets_status",
            "status",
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
        ForeignKey("organization_regions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    control_set_code = Column(
        String(80),
        nullable=False,
        unique=True,
        index=True,
    )

    name = Column(String(200), nullable=False)

    description = Column(Text, nullable=True)

    status = Column(
        String(30),
        nullable=False,
        default="draft",
    )

    current_version_number = Column(
        Integer,
        nullable=False,
        default=1,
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

    finalized_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    finalized_at = Column(DateTime(timezone=True), nullable=True)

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
