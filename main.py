
from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import text

from database import get_db

app = FastAPI(
    title="GRC Automation Platform",
    description="Governance, Risk and Compliance Automation API",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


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
        return {
            "status": "error",
            "database": "connection_failed",
            "message": "Database connection could not be established"
        }


@app.get("/api/v1")
def api_info():
    return {
        "name": "GRC Automation API",
        "version": "1.0.0",
        "modules": [
            "Risk Management",
            "Compliance Management",
            "Audit Management",
            "Policy Management",
            "Vendor Risk Management"
        ]
    }
