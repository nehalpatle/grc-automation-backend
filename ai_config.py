
import os

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Column, Integer, String, DateTime, func
from sqlalchemy.orm import Session

from database import Base, engine, get_db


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
    provider = Column(
        String(30),
        nullable=False,
        default="groq"
    )
    model = Column(
        String(120),
        nullable=False,
        default="openai/gpt-oss-120b"
    )
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now()
    )


class AIConfigurationUpdate(BaseModel):
    provider: str = Field(min_length=1, max_length=30)
    model: str = Field(min_length=1, max_length=120)


def get_or_create_setting(db: Session):
    AIConfiguration.__table__.create(
        bind=engine,
        checkfirst=True
    )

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
            if provider == "gemini":
                model = os.getenv(
                    "GEMINI_MODEL",
                    "gemini-2.5-flash"
                )
            else:
                model = os.getenv(
                    "GROQ_MODEL",
                    "openai/gpt-oss-120b"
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


@router.get("/")
def get_ai_configuration(db: Session = Depends(get_db)):
    try:
        setting = get_or_create_setting(db)

        return {
            "status": "success",
            "provider": setting.provider,
            "model": setting.model,
            "available_providers": [
                {
                    "id": "gemini",
                    "name": "Google Gemini",
                    "models": [
                        {"id": model_id, "name": name}
                        for model_id, name in AVAILABLE_MODELS["gemini"].items()
                    ]
                },
                {
                    "id": "groq",
                    "name": "Groq",
                    "models": [
                        {"id": model_id, "name": name}
                        for model_id, name in AVAILABLE_MODELS["groq"].items()
                    ]
                }
            ]
        }

    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Unable to load AI configuration. Check database connection."
        ) from exc


@router.put("/")
def update_ai_configuration(
    request: AIConfigurationUpdate,
    db: Session = Depends(get_db)
):
    provider = request.provider.strip().lower()
    model = request.model.strip()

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

    try:
        setting = get_or_create_setting(db)

        setting.provider = provider
        setting.model = model

        db.commit()
        db.refresh(setting)

        return {
            "status": "success",
            "message": "AI configuration updated successfully.",
            "provider": setting.provider,
            "model": setting.model
        }

    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Unable to save AI configuration. Check database connection."
        ) from exc
