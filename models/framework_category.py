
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


class FrameworkCategory(Base):
    __tablename__ = "framework_categories"

    __table_args__ = (
        UniqueConstraint(
            "framework_version_id",
            "category_code",
            name="uq_framework_category_code",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    framework_version_id = Column(
        Integer,
        ForeignKey("framework_versions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    parent_category_id = Column(
        Integer,
        ForeignKey("framework_categories.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    category_code = Column(String(80), nullable=False)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)

    display_order = Column(Integer, default=0, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)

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
