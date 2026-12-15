VIGILANT GRC - PATCH NOTES (2026-12-15)

Changes in this patch:
1. Subsidiary workspace region context now accepts either region.region_id or region.id.
2. Assessment creation sends the active subsidiary's organization_id, subsidiary_id and region_id.
3. Existing assessment workflow reads backfill a missing assessment.region_id from the linked subsidiary record.
4. Module 00 Control Selection now displays Framework and Framework Version selectors populated from the existing Framework Modules APIs.
5. Selecting a framework version updates the assessment through PATCH /api/v1/assessments/{id}; the backend validates that the version is active.
6. Regional AI suggestion loading uses the assessment's region, with active subsidiary workspace region as fallback.
7. Updating an assessment's subsidiary keeps its region aligned with that subsidiary unless an explicit valid region is supplied.

IMPORTANT DATABASE MIGRATION BLOCKER:
The supplied source tree does not contain Alembic revision b7c4d2e91f30, but the user's Neon database reports that revision as its current version. Do NOT stamp the database, delete alembic_version, reset Neon, or invent a no-op migration. The missing revision's original migration file and parent revision must be recovered from the exact source branch/commit that created it before applying migrations. Until this is reconciled, workflow endpoints that query assessment_workflows may still return HTTP 500 if the table migration is absent. This patch does not claim to resolve that unknown database history.

Validation:
- Backend Python syntax compilation passed.
- Frontend production build was not completed because Vite dependencies were unavailable in this environment.
- Live API/database integration was not tested.
