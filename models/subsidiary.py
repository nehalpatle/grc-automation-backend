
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


class Subsidiary(Base):
    __tablename__ = "subsidiaries"

    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "subsidiary_code",
            name="uq_subsidiary_org_code",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    region_id = Column(
        Integer,
        ForeignKey("organization_regions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    subsidiary_code = Column(String(40), nullable=False)
    name = Column(String(200), nullable=False, index=True)
    industry = Column(String(150), nullable=True)
    website = Column(String(500), nullable=True)
    description = Column(Text, nullable=True)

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
