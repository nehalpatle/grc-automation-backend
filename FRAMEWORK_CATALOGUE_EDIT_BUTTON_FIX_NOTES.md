VIGILANT GRC — FRAMEWORK CATALOGUE VISIBILITY + EDIT BUTTON FIX

Source
------
Applied to the newly uploaded source archives:
- grc-frontend(4).zip
- grc-automation-backend(7).zip

Root cause
----------
The RegionalControlSetBuilderPage had been changed to show only requirements whose validation_status was exactly "approved". The existing ControlSelectionPage does not use that rule: it shows active requirements unless they are explicitly rejected (and defaults a missing status to approved). Therefore, valid existing framework controls could exist in the framework catalogue and in the existing selection UI while the regional picker showed zero.

Frontend fix
------------
- Both initial framework loading and framework-version switching now use the same eligibility rule as the existing ControlSelectionPage: active (not false/0) and not explicitly rejected; a missing status defaults to approved.
- This preserves the existing framework catalogue behaviour and displays existing active draft/imported requirements as they are shown in the original control-selection experience.
- The redundant "Edit Control Set" action is hidden while the version is a draft, because draft controls are already editable directly. The action remains available for a finalized version to create an editable draft copy.
- Existing Control Selection page was not modified.

Backend fix
-----------
- Regional framework requirement validation now matches the existing picker: it rejects explicitly inactive or explicitly rejected requirements, rather than requiring validation_status to equal "approved".
- It continues to verify that the requirement belongs to an active framework version and an active framework accessible to the organization.
- This prevents the picker from displaying a control that the regional add API then rejects solely because its status is draft/imported.

Validation
----------
- Python compilation of modules/regional_control_sets.py passed.
- Babel JSX parser passed for RegionalControlSetBuilderPage.jsx.
- Vite production build could not run in this environment because the installed node_modules lacks the platform-specific @rolldown/binding-linux-x64-gnu native module.
- No live database/API test was run.
- Frontend dist/ was excluded from the ZIP because it could not be rebuilt here; run npm install and npm run build on your Windows machine before deploying the generated dist.
- No database migration was added.
