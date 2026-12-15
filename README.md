# VIGILANT GRC Platform — Backend

FastAPI backend for the analyst-operated, multi-organization VIGILANT Governance, Risk and Compliance platform.

## Core capabilities

- Internal authentication, role-based permissions and organization access isolation.
- Parent organization, region, subsidiary and analyst assignment management.
- Global and organization-owned framework libraries, versions, categories and requirements.
- Generic AI-assisted framework ingestion from public URLs, uploaded documents, analyst discovery prompts and pasted source text.
- Source-grounded extraction with linked-publication retrieval, hierarchy preservation, evidence excerpt verification and analyst review before saving.
- Gemini and Groq provider configuration, including organization-level overrides.
- Evidence extraction and existing spreadsheet-based compliance evaluation workflows.
- Draft-only framework ingestion with audit records; no AI preview is automatically saved or approved.

## Requirements

- Python 3.11 or newer (the project has also been used with Python 3.13).
- PostgreSQL database (Neon is supported).
- Gemini and/or Groq API key configured as backend environment variables.

Install dependencies:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Create a local `.env` from `.env.example` and configure at minimum `DATABASE_URL` plus the provider API key(s) you intend to use. Never commit `.env`.

Run locally:

```powershell
uvicorn main:app --reload
```

API documentation is available at `/docs`. Health check: `/health`.

## Framework ingestion

`POST /api/v1/framework-ingestion/preview` supports `builder`, `url`, `document` and `prompt`. All methods use the same source-grounded extraction schema and preview response. URL mode retrieves the supplied page and relevant linked publications; large source text is split into bounded overlapping AI segments and merged before preview. The hierarchy is inferred from the source rather than hardcoded to a particular framework.

`POST /api/v1/framework-ingestion/save` persists only after `review_confirmed: true`. Imported requirements remain in `draft` status pending separate human approval.

See `FRAMEWORK_INGESTION_IMPLEMENTATION.md` for request fields and payload examples.


## Subsidiary-specific meeting scheduler update

Meetings now support an optional `subsidiary_id`. Existing meetings remain organization-level (`subsidiary_id = NULL`) and are not deleted. Apply the database migration after deploying the updated backend:

```powershell
.\.venv\Scripts\alembic.exe upgrade head
```

The meeting list and reminders APIs accept `subsidiary_id` to scope results to one subsidiary. New meetings can be assigned to a subsidiary from the Meeting Scheduler.
