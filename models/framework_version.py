
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    UniqueConstraint,
    func,
)

from database import Base


class FrameworkVersion(Base):
    __tablename__ = "framework_versions"

    __table_args__ = (
        UniqueConstraint(
            "framework_id",
            "version_code",
            name="uq_framework_version_code",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    framework_id = Column(
        Integer,
        ForeignKey("frameworks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    version_code = Column(String(80), nullable=False)
    version_name = Column(String(200), nullable=True)

    publication_date = Column(Date, nullable=True)
    effective_date = Column(Date, nullable=True)
    retirement_date = Column(Date, nullable=True)

    description = Column(Text, nullable=True)

    is_current = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)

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
