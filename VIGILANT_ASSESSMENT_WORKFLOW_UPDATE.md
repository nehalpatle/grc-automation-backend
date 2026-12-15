# VIGILANT Assessment Workflow Update

## Implemented workflow

1. Create an assessment with organization, region, subsidiary and framework version.
2. Open Compliance Management → Control Selection & Assessment (Module 00). Select controls from the assessment framework, upload a control workbook, load AI recommendations, or add/edit controls manually. Save the control scope against the assessment. Changes are versioned and recorded in `assessment_workflows.control_changes`.
3. Export the client control workbook. It includes assessment, organization, region, subsidiary name, scope version, and Control Number, Control Name, Control Requirement, Control Operation and Control Rule.
4. Run Module 01 Evidence Checker. When an assessment is active, it uses the saved Module 00 controls and stores checked evidence with the assessment.
5. Open Module 02 Compliance Evaluation. It loads the saved assessment control scope automatically. Upload evidence only; the backend builds the evaluator workbook from the saved controls, runs the existing AI evaluator, and persists the result and evidence files.
6. Edit AI point comments/statuses and overall notes. Human review is optional. Save edits or approve the latest run. The assigned reviewer can save review changes when assigned to the assessment.
7. Export the client evaluation/improvement workbook. It includes the subsidiary identity, evaluation statuses, evidence references and client improvement plan/deadline/remarks columns.
8. Import the client's completed workbook in Client Improvement Plan.
9. Run Module 04 Re-Evaluation. It evaluates the full current saved control scope with the newly uploaded evidence and appends a new evaluation run; previous runs remain in history.

## Backend changes

- `POST /api/v1/assessments/{assessment_id}/workflow/evaluate`: evaluates all controls saved in Module 00; no client-supplied control list is accepted.
- `PUT /api/v1/assessments/{assessment_id}/workflow/evaluations/latest`: persists analyst edits and optional human review on the latest run without replacing earlier runs.
- Existing workflow routes persist control scope, control changes, evidence, evaluation runs, client improvement plans, exports and full re-evaluation.

## Database migration

The source includes migration `8f4b2a1c9d30_add_assessment_workflow_persistence.py`. From the backend root, activate the project's virtual environment and run:

```powershell
.\.venv\Scripts\Activate.ps1
alembic upgrade head
```

Do not run migrations against production without a database backup. The workflow stores evidence file bytes in PostgreSQL; account for database storage and backup requirements.

## Environment

Copy `.env.example` to `.env` for local development and set `DATABASE_URL` and the AI provider configuration required by the existing application. Never commit `.env`.
