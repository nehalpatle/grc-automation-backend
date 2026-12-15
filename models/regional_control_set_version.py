
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    DateTime,
    ForeignKey,
    UniqueConstraint,
    Index,
    func,
)

from database import Base


class RegionalControlSetVersion(Base):
    __tablename__ = "regional_control_set_versions"

    __table_args__ = (
        UniqueConstraint(
            "regional_control_set_id",
            "version_number",
            name="uq_regional_control_set_version",
        ),
        Index(
            "ix_regional_control_set_versions_status",
            "status",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    regional_control_set_id = Column(
        Integer,
        ForeignKey("regional_control_sets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    version_number = Column(Integer, nullable=False)
    version_name = Column(String(100), nullable=True)
    description = Column(Text, nullable=True)

    configuration_method = Column(
        String(30),
        nullable=False,
        default="manual",
    )

    status = Column(
        String(30),
        nullable=False,
        default="draft",
    )

    source_file_name = Column(String(255), nullable=True)
    source_file_reference = Column(String(500), nullable=True)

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
