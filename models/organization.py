
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    Boolean,
    DateTime,
    func,
)
from database import Base


class Organization(Base):
    __tablename__ = "organizations"

    id = Column(Integer, primary_key=True, index=True)

    organization_code = Column(
        String(30),
        unique=True,
        nullable=False,
        index=True,
    )

    name = Column(String(200), nullable=False, index=True)

    industry = Column(String(150), nullable=False)

    guidelines = Column(Text, nullable=True)

    website = Column(String(500), nullable=True)

    description = Column(Text, nullable=True)

    is_active = Column(Boolean, nullable=False, default=True)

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
