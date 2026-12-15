import os

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import (
    Column, Integer, String, DateTime, ForeignKey, func
)
from sqlalchemy.orm import Session

from database import Base, engine, get_db
from modules.auth import get_current_user
from models import User
from services.permission_service import require_permission
from services.organization_access_service import require_organization_access


router = APIRouter(
    prefix="/api/v1/ai-config",
    tags=["AI Configuration"]
)


AVAILABLE_MODELS = {
    "gemini": {
        "gemini-2.5-flash": "Gemini 2.5 Flash"
    },
    "groq": {
        "openai/gpt-oss-120b": "GPT OSS 120B",
        "openai/gpt-oss-20b": "GPT OSS 20B"
    }
}


class AIConfiguration(Base):
    __tablename__ = "ai_configuration"

    id = Column(Integer, primary_key=True)
    provider = Column(String(30), nullable=False, default="groq")
    model = Column(String(120), nullable=False, default="openai/gpt-oss-120b")
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now()
    )


class OrganizationAIConfiguration(Base):
    __tablename__ = "organization_ai_configurations"

    id = Column(Integer, primary_key=True)
    organization_id = Column(
        Integer,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True
    )
    provider = Column(String(30), nullable=False)
    model = Column(String(120), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False
    )


class AIConfigurationUpdate(BaseModel):
    organization_id: int = Field(gt=0)
    provider: str = Field(min_length=1, max_length=30)
    model: str = Field(min_length=1, max_length=120)


def get_or_create_setting(db: Session):
    AIConfiguration.__table__.create(bind=engine, checkfirst=True)

    setting = (
        db.query(AIConfiguration)
        .filter(AIConfiguration.id == 1)
        .first()
    )

    if not setting:
        provider = os.getenv("AI_PROVIDER", "groq").lower()

        if provider not in AVAILABLE_MODELS:
            provider = "groq"

        model = os.getenv("AI_MODEL", "").strip()

        if not model:
            model = (
                os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
                if provider == "gemini"
                else os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
            )

        if model not in AVAILABLE_MODELS[provider]:
            model = next(iter(AVAILABLE_MODELS[provider]))

        setting = AIConfiguration(
            id=1,
            provider=provider,
            model=model
        )
        db.add(setting)
        db.commit()
        db.refresh(setting)

    return setting


def get_organization_setting(db: Session, organization_id: int):
    setting = (
        db.query(OrganizationAIConfiguration)
        .filter(
            OrganizationAIConfiguration.organization_id == organization_id
        )
        .first()
    )

    if setting:
        return setting, True

    return get_or_create_setting(db), False


def get_available_providers():
    return [
        {
            "id": provider_id,
            "name": provider_name,
            "models": [
                {"id": model_id, "name": name}
                for model_id, name in AVAILABLE_MODELS[provider_id].items()
            ]
        }
        for provider_id, provider_name in [
            ("gemini", "Google Gemini"),
            ("groq", "Groq")
        ]
    ]


def validate_provider_credentials(provider: str):
    if provider == "gemini":
        if not (
            os.getenv("GEMINI_API_KEY", "").strip()
            or os.getenv("AI_API_KEY", "").strip()
        ):
            raise HTTPException(
                status_code=400,
                detail="Gemini API key is not configured on the backend."
            )

    if provider == "groq":
        if not (
            os.getenv("GROQ_API_KEY", "").strip()
            or os.getenv("AI_API_KEY", "").strip()
        ):
            raise HTTPException(
                status_code=400,
                detail="Groq API key is not configured on the backend."
            )


def validate_selection(provider: str, model: str):
    provider = provider.strip().lower()
    model = model.strip()

    if provider not in AVAILABLE_MODELS:
        raise HTTPException(
            status_code=400,
            detail="Unsupported AI provider."
        )

    if model not in AVAILABLE_MODELS[provider]:
        raise HTTPException(
            status_code=400,
            detail="Unsupported model for the selected provider."
        )

    validate_provider_credentials(provider)
    return provider, model


@router.get("/")
def get_ai_configuration(
    organization_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.manage")
    )
):
    try:
        require_organization_access(db, current_user, organization_id)

        setting, is_overridden = get_organization_setting(
            db, organization_id
        )

        return {
            "status": "success",
            "organization_id": organization_id,
            "provider": setting.provider,
            "model": setting.model,
            "configuration_scope": (
                "organization" if is_overridden else "global_default"
            ),
            "is_overridden": is_overridden,
            "available_providers": get_available_providers()
        }

    except HTTPException:
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Unable to load AI configuration. Check database connection."
        ) from exc


@router.put("/")
def update_ai_configuration(
    request: AIConfigurationUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.manage")
    )
):
    require_organization_access(
        db, current_user, request.organization_id
    )

    provider, model = validate_selection(
        request.provider, request.model
    )

    try:
        setting = (
            db.query(OrganizationAIConfiguration)
            .filter(
                OrganizationAIConfiguration.organization_id
                == request.organization_id
            )
            .first()
        )

        if setting:
            setting.provider = provider
            setting.model = model
        else:
            setting = OrganizationAIConfiguration(
                organization_id=request.organization_id,
                provider=provider,
                model=model
            )
            db.add(setting)

        db.commit()
        db.refresh(setting)

        return {
            "status": "success",
            "message": "Organization AI configuration updated successfully.",
            "organization_id": setting.organization_id,
            "provider": setting.provider,
            "model": setting.model,
            "configuration_scope": "organization",
            "is_overridden": True
        }

    except HTTPException:
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Unable to save AI configuration. Check database connection."
        ) from exc
