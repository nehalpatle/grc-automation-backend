
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    func,
    text,
)

from database import Base


class Framework(Base):
    __tablename__ = "frameworks"

    __table_args__ = (
        Index(
            "uq_global_framework_code",
            "framework_code",
            unique=True,
            postgresql_where=text("organization_id IS NULL"),
        ),
        Index(
            "uq_org_framework_code",
            "organization_id",
            "framework_code",
            unique=True,
            postgresql_where=text("organization_id IS NOT NULL"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    framework_code = Column(String(50), nullable=False, index=True)
    name = Column(String(200), nullable=False, index=True)
    description = Column(Text, nullable=True)

    framework_type = Column(
        String(50),
        nullable=False,
        default="standard",
    )

    issuing_authority = Column(String(200), nullable=True)
    official_website = Column(String(500), nullable=True)

    is_custom = Column(Boolean, nullable=False, default=False)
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
