
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(
    title="GRC Automation Platform",
    description="Governance, Risk and Compliance Automation API",
    version="1.0.0"
)

# CORS configuration (we will restrict origins after frontend setup)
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
