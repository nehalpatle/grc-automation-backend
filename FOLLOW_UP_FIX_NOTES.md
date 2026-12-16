VIGILANT GRC — FOLLOW-UP FIXES

Changes:
1. AI recommendations now start unchecked. The user must manually select which suggestions to add.
2. Adding AI recommendations merges the server-refreshed controls with the current selection, preserving existing framework controls.
3. The finalized set action is labelled "Edit Control Set"; it creates a draft copy of the existing version, preserving selected controls.
4. Added a backend PUT endpoint to edit regional Control Set name and description, and UI to save those details.
5. The old Control Selection route now opens Saved Assessment Evaluation (evidence upload/evaluation), not the legacy manual control picker. The active regional Control Set snapshot is the assessment control source.
6. Assessment Management filters the list to the active subsidiary.
7. Saved Assessment Evaluation filters assessments by the active subsidiary, avoids loading an old assessment ID from another subsidiary, and selects a valid assessment in the current scope.
8. Opening a different subsidiary clears the previously active assessment ID/name from session storage.

Validation:
- Babel parser passed on all changed frontend JS/JSX files.
- Python py_compile passed for modules/assessments.py and modules/regional_control_sets.py.
- No production Vite build or live database/API integration test was completed in this environment.
- No database migration was added.
