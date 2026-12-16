VIGILANT GRC — REGIONAL FRAMEWORK / CONTROL SET UPDATE

What changed in this update
---------------------------
Frontend:
1. Framework Management and Regional Control Set Management are no longer exposed as subsidiary-level sidebar modules for customer roles. They are opened from the two cards on the Region Dashboard.
2. The Region Dashboard restores the last selected region after returning from either dedicated page.
3. Framework count on the Region Dashboard now uses the available framework catalogue (shared + organization frameworks), rather than the "frameworks in use" aggregate.
4. The existing Regional Control Set page design and existing framework checkbox/control checklist design are preserved.
5. After a regional draft is created or opened, the existing page now exposes three methods on that same draft:
   - Framework Selection
   - Upload Controls
   - AI Suggestions
6. Framework Selection keeps the existing interaction: choose framework(s), load approved requirements, tick the controls to retain, and add the selected controls.
7. Control Set creation/listing is scoped to the selected region and excludes legacy subsidiary-scoped sets.
8. The create form is hidden when a regional Control Set already exists, consistent with one common set per region.
9. The created draft is loaded immediately so the user can continue into control selection without manually navigating to another hidden page.
10. Framework catalogue loading includes shared and organization frameworks and de-duplicates by framework ID.

Backend:
- No backend source changes were required for this correction. The supplied backend already creates region-scoped Control Sets with subsidiary_id=None, enforces one active common Control Set per region, and assessment creation resolves the subsidiary's region and snapshots the active regional Control Set version and controls.

Validation performed
--------------------
- Backend Python compileall: PASS.
- Babel syntax parse for changed frontend files: PASS.
- Vite production build: NOT COMPLETED in this Linux environment because the supplied Vite/Rolldown package is missing its platform-specific native binding. Run `npm install` and `npm run build` on the Windows development machine before deploying.
- No live API/database integration test was run.
- Existing Neon/Alembic history was not modified. The previously reported missing revision b7c4d2e91f30 remains a separate deployment blocker; do not reset/stamp/delete the database migration state.

Deployment
----------
Frontend:
1. Extract the frontend ZIP.
2. On Windows, run `npm install`.
3. Run `npm run build`.
4. Upload the CONTENTS of the generated `dist` folder to InfinityFree `htdocs` (after backing up the current site).
5. Test in a private/incognito browser window.

Backend:
- This ZIP repackages the supplied backend source without the local .env, .git, virtual environment, or Python cache. It has no backend code change in this update.
- Do not deploy a backend migration or reset the Neon database for this UI correction.
