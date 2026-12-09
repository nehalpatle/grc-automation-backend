from dotenv import load_dotenv
load_dotenv()
from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import text

from database import get_db
from gemini_service import generate_gemini_response
from evidence_checker import router as evidence_router


app = FastAPI(
    title="GRC Automation Platform",
    description="Governance, Risk and Compliance Automation API",
    version="1.0.0"
)


# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Register Module 1: Evidence Checker
app.include_router(evidence_router)


class AITestRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=5000)


@app.get("/")
def home():
    return {
        "message": "GRC Automation Backend is running!",
        "status": "success",
        "version": "1.0.0"
    }


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "application": "GRC Automation"
    }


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
        raise HTTPException(
            status_code=503,
            detail="Database connection failed."
        )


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
            "Evidence Checker"
        ]
    }


@app.post("/ai-test")
async def ai_test(request: AITestRequest):
    try:
        answer = await generate_gemini_response(request.prompt)

        return {
            "status": "success",
            "model": "Gemini",
            "response": answer
        }

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    except RuntimeError:
        raise HTTPException(
            status_code=502,
            detail=(
                "Gemini request failed. Check the API key, "
                "model availability and usage limits."
            )
        )
