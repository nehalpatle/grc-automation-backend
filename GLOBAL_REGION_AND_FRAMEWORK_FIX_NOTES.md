VIGILANT GRC — CONSOLIDATED GLOBAL REGION + FRAMEWORK REQUIREMENT FIX

1) Regional Control Set creation (all regions)
- The shared create endpoint no longer reads payload.subsidiary_id (that field is not in ControlSetCreate).
- It validates organization + active region and creates exactly one shared regional set with subsidiary_id=None.
- This is a shared endpoint fix, so it applies to every region, not just Europe.

2) Framework requirement selection/persistence
- Backend now fetches the requirement by primary key, then normalizes status in Python using strip().casefold().
- NULL status retains the legacy default of approved; explicit statuses other than approved are rejected.
- Explicit inactive records are rejected; true/legacy NULL active values remain accepted.
- Error responses now distinguish missing requirement from an existing but non-selectable requirement and include normalized status/active state.
- Existing framework version active, framework active, and organization ownership checks remain in place.
- Frontend filters picker rows to approved status after trim/case normalization and excludes false/zero active flags in both initial loading and version changes.

Validation:
- Python py_compile passed for backend/modules/regional_control_sets.py.
- Babel JSX parser passed for RegionalControlSetBuilderPage.jsx.
- ZIP integrity is checked after packaging.
- No live database/API integration test or full Vite production build was run. Test locally before deployment.
- No database migration is included or required by these code changes.
