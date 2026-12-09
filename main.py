
from dotenv import load_dotenv

# Load environment variables first
load_dotenv()

import logging
from compliance_evaluator import router as compliance_router
from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import text

from database import get_db
from gemini_service import generate_gemini_response, get_ai_config

from evidence_checker import router as evidence_router
from ai_config import router as ai_config_router


# --------------------------------------------------
# LOGGING
# --------------------------------------------------

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# --------------------------------------------------
# APPLICATION
# --------------------------------------------------

app = FastAPI(
    title="GRC Automation Platform",
    description="Governance, Risk and Compliance Automation API",
    version="1.0.0"
)

print("GRC MAIN.PY LOADED")
print("DOCS URL:", app.docs_url)

# --------------------------------------------------
# CORS
# --------------------------------------------------

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --------------------------------------------------
# REGISTER ROUTERS
# --------------------------------------------------

# Module 1: Evidence Checker
app.include_router(evidence_router)
app.include_router(compliance_router)

# AI Configuration
app.include_router(ai_config_router)


# --------------------------------------------------
# REQUEST MODELS
# --------------------------------------------------

class AITestRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=5000)


# --------------------------------------------------
# HOME
# --------------------------------------------------

@app.get("/")
def home():
    return {
        "message": "GRC Automation Backend is running!",
        "status": "success",
        "version": "1.0.0"
    }


# --------------------------------------------------
# HEALTH CHECK
# --------------------------------------------------

@app.get("/health")
def health():
    return {
        "status": "healthy",
        "application": "GRC Automation"
    }


# --------------------------------------------------
# DATABASE CHECK
# --------------------------------------------------

@app.get("/db-check")
def database_check(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))

        return {
            "status": "success",
            "database": "connected",
            "message": "Neon PostgreSQL connection successful"
        }

    except Exception:
        logger.exception("Database connection failed")

        raise HTTPException(
            status_code=503,
            detail="Database connection failed."
        )


# --------------------------------------------------
# API INFORMATION
# --------------------------------------------------

@app.get("/api/v1")
def api_info():
    return {
        "name": "GRC Automation API",
        "version": "1.0.0",
        "modules": [
            "Evidence Checker",
            "Compliance Evaluation Engine",
            "Approved Assessment Write-Back Engine",
            "Re-Evaluation Engine"
        ],
        "implemented_modules": [
            "Evidence Checker",
            "AI Configuration"
        ]
    }


# --------------------------------------------------
# AI PROVIDER INFORMATION
# --------------------------------------------------

@app.get("/ai-provider")
def ai_provider_info():
    try:
        provider, _, model = get_ai_config()

        return {
            "status": "success",
            "provider": provider,
            "model": model
        }

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )


# --------------------------------------------------
# AI CONNECTION TEST
# --------------------------------------------------

@app.post("/ai-test")
async def ai_test(request: AITestRequest):
    try:
        answer = await generate_gemini_response(request.prompt)

        provider, _, model = get_ai_config()

        return {
            "status": "success",
            "provider": provider,
            "model": model,
            "response": answer
        }

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    except RuntimeError as exc:
        logger.exception("AI provider request failed")

        raise HTTPException(
            status_code=502,
            detail=str(exc)
        )

    except Exception:
        logger.exception("Unexpected AI test error")

        raise HTTPException(
            status_code=500,
            detail="An unexpected AI service error occurred."
        )
print("\n========== REGISTERED ROUTES ==========")
for route in app.routes:
    print(
        getattr(route, "path", "No path"),
        getattr(route, "methods", "")
    )
print("=======================================")