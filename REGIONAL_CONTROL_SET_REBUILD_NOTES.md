VIGILANT GRC — REGIONAL CONTROL SET REBUILD

Source basis
------------
Built from the latest uploaded frontend ZIP (grc-frontend(3).zip) and backend ZIP (grc-automation-backend(6).zip).

Frontend
--------
1. Added RegionalControlSetBuilderPage, reusing the existing ControlSelectionPage visual system/classes (framework cards, per-framework version selector, control checklist, Excel upload selection, AI suggestions, selected controls list).
2. The Control Selection & Assessment page source itself remains unchanged; its assessment selector and assessment save/export actions are not copied into the regional builder.
3. Added two cards to the Region Dashboard: Framework Creation and Regional Control Set.
4. Framework Creation opens the existing FrameworkManagementPage; its design/component was not changed.
5. Regional Control Set opens a separate region-specific page and has a back-to-region-dashboard action.
6. The builder uses organization + region only, filters out legacy subsidiary-specific sets, and creates the common set with subsidiary_id=null.
7. Framework selection loads active framework versions and requirements. Checked controls are saved to the same regional draft through the regional framework-control API.
8. Excel upload uses regional preview/import endpoints. The user can select individual preview rows before import.
9. AI suggestions load/generate region-scoped recommendations and approve selected suggestions into the same draft.
10. Manual/additional controls can be added, edited and removed.
11. A finalized set can be edited by creating a new draft version; the previous finalized version is copied into that draft so edits start from the current baseline.
12. The old Framework and Control Selection entries are hidden from customer-role sidebar navigation; these actions are launched from the Region Dashboard cards.
13. Framework catalogue count on the Region Dashboard uses available framework records rather than only frameworks already in use.

Backend
-------
1. Creating a new draft version copies the existing framework and mandatory controls from the latest version.
2. Assessment creation derives region from the selected subsidiary (the subsidiary's assigned region is authoritative).
3. For a regional assessment, creation requires a finalized common regional Control Set and seeds AssessmentWorkflow.controls from that exact active version. This is the assessment snapshot; later regional edits do not rewrite the assessment's stored controls.
4. Regional Excel import accepts selected_rows so only checked preview rows are imported.

Validation and limitations
--------------------------
- Babel parser: PASS for the changed frontend JSX/JS files.
- Python py_compile: PASS for modules/assessments.py and modules/regional_control_sets.py.
- Vite production build: NOT completed. The available Linux node_modules is missing the platform-specific Rolldown native binding. On Windows, run npm install then npm run build.
- No live database/API integration test was run. Do not deploy without first testing locally.
- No database schema migration was added. Existing assessment_workflows table/model is reused.
- The original ControlSelectionPage and FrameworkManagementPage designs/components were not edited.

Local test
----------
1. Back up the current frontend/backend folders.
2. Extract the frontend ZIP over a clean frontend folder.
3. Run npm install, then npm run dev.
4. Open Region Dashboard, select a region, and test Framework Creation and Regional Control Set.
5. In a draft, select framework cards, tick controls, save; preview Excel and select rows to import; load/generate AI suggestions and approve selected; add a manual control; finalize.
6. Create an assessment for a subsidiary in that region. It should start with the finalized regional controls in its assessment workflow.
7. Test creating a new editable version; it should contain the previously finalized controls.
