
from dotenv import load_dotenv

# Load environment variables before importing database modules.
load_dotenv()

import logging

from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import text

from compliance_evaluator import router as compliance_router
from reviewer_engines import router as reviewer_engines_router
from evidence_checker import router as evidence_router
from ai_config import router as ai_config_router

from database import get_db
from gemini_service import generate_gemini_response, get_ai_config

from modules.auth import router as auth_router
from modules.users import router as users_router
from modules.organizations import router as organizations_router
from modules.organization_regions import router as organization_regions_router
from modules.organization_assignments import router as organization_assignments_router
from modules.subsidiaries import router as subsidiaries_router
from modules.subsidiary_assignments import router as subsidiary_assignments_router
from modules.dashboard import router as dashboard_router
from modules.frameworks import router as frameworks_router
from modules.framework_versions import router as framework_versions_router
from modules.framework_categories import router as framework_categories_router
from modules.framework_requirements import router as framework_requirements_router
from modules.framework_ingestion import router as framework_ingestion_router
from modules.roles import router as roles_router
from modules.regional_control_sets import router as regional_control_sets_router
from modules.meetings import router as meetings_router
from modules.assessments import router as assessments_router
from modules.assessment_workflow import router as assessment_workflow_router

# --------------------------------------------------
# LOGGING
# --------------------------------------------------

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# --------------------------------------------------
# APPLICATION
# --------------------------------------------------

app = FastAPI(
    title="VIGILANT GRC Platform",
    description="Governance, Risk and Compliance Automation API",
    version="1.0.0",
)

print("VIGILANT MAIN.PY LOADED")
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

# Evidence and Compliance
app.include_router(evidence_router)
app.include_router(compliance_router)
app.include_router(reviewer_engines_router)

# AI Configuration
app.include_router(ai_config_router)

# Authentication and Internal User Management
app.include_router(auth_router)
app.include_router(users_router)

# Organisation Management
app.include_router(organizations_router)
app.include_router(organization_regions_router)
app.include_router(organization_assignments_router)
app.include_router(subsidiaries_router)
app.include_router(subsidiary_assignments_router)
app.include_router(dashboard_router)
# Framework Management
app.include_router(frameworks_router)
app.include_router(framework_versions_router)
app.include_router(framework_categories_router)
app.include_router(framework_requirements_router)
app.include_router(framework_ingestion_router)
# Role and Permission Management
app.include_router(roles_router)
app.include_router(regional_control_sets_router)
app.include_router(meetings_router)
app.include_router(assessments_router)
app.include_router(assessment_workflow_router)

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
        "message": "VIGILANT GRC Backend is running!",
        "status": "success",
        "version": "1.0.0",
    }


# --------------------------------------------------
# HEALTH CHECK
# --------------------------------------------------

@app.get("/health")
def health():
    return {
        "status": "healthy",
        "application": "VIGILANT GRC Platform",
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
            "message": "Neon PostgreSQL connection successful",
        }

    except Exception:
        logger.exception("Database connection failed")

        raise HTTPException(
            status_code=503,
            detail="Database connection failed.",
        )


# --------------------------------------------------
# API INFORMATION
# --------------------------------------------------

@app.get("/api/v1")
def api_info():
    return {
        "name": "VIGILANT GRC API",
        "version": "1.0.0",
        "modules": [
            "Evidence Checker",
            "Compliance Evaluation Engine",
            "Approved Assessment Write-Back Engine",
            "Re-Evaluation Engine",
        ],
        "implemented_modules": [
            "Evidence Checker",
            "AI Configuration",
            "Organisation Management",
            "Internal User Management",
            "Organisation User Assignments",
            "Framework Library",
            "Framework Requirements",
            "Framework Ingestion",
            "Meeting Scheduler and Engagement History",
            "Meeting Reminders and Action Items",
        ],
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
            "model": model,
        }

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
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
            "response": answer,
        }

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        )

    except RuntimeError as exc:
        logger.exception("AI provider request failed")

        raise HTTPException(
            status_code=502,
            detail=str(exc),
        )

    except Exception:
        logger.exception("Unexpected AI test error")

        raise HTTPException(
            status_code=500,
            detail="An unexpected AI service error occurred.",
        )


# --------------------------------------------------
# REGISTERED ROUTES
# --------------------------------------------------

print("\n========== REGISTERED ROUTES ==========")

for route in app.routes:
    print(
        getattr(route, "path", "No path"),
        getattr(route, "methods", ""),
    )

print("=======================================")


