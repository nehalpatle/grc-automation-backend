VIGILANT GRC — FRAMEWORK REQUIREMENT APPROVAL + EDIT BUTTON FIX

Frontend:
- The Edit Control Set button is now visible in both draft and finalized states.
- In a draft, clicking it confirms the user is already in edit mode instead of attempting to create another draft.
- On a finalized set, it creates the editable draft version as before.
- Framework catalogue loading now chooses an active version only; inactive current versions are not selected.
- Inactive framework versions are omitted from the version dropdown.

Backend:
- Framework requirement lookup is now case-insensitive for APPROVED and treats NULL validation_status / is_active values as the same defaults the picker uses (approved/active).
- Rejection remains blocked; explicitly inactive or non-approved requirements remain blocked.
- Error message now explains to refresh and select an approved requirement.

Validation:
- Python py_compile returned success for modules/regional_control_sets.py.
- Babel JSX parser passed for RegionalControlSetBuilderPage.jsx.
- No live database/API test or full frontend production build was run.
