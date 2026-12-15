from pathlib import Path

p = Path("modules/subsidiary_assignments.py")
s = p.read_text(encoding="utf-8")

if "def list_eligible_analysts(" not in s:
    marker = '@router.post("/", response_model=AssignmentResponse)'

    endpoint = '''

@router.get("/analysts/")
def list_eligible_analysts(
    organization_id: int,
    subsidiary_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    authorize_manager(db, current_user, organization_id, "subsidiaries.view")
    validate_scope(db, organization_id, subsidiary_id)

    eligible_users = (
        db.query(User)
        .join(
            OrganizationUserAssignment,
            OrganizationUserAssignment.user_id == User.id,
        )
        .filter(
            User.is_active.is_(True),
            OrganizationUserAssignment.organization_id == organization_id,
            OrganizationUserAssignment.is_active.is_(True),
        )
        .order_by(User.full_name.asc())
        .all()
    )

    return [
        {
            "id": user.id,
            "full_name": user.full_name,
            "email": user.email,
        }
        for user in eligible_users
        if "grc_analyst" in role_names(user)
    ]

'''

    if marker not in s:
        raise SystemExit("Insertion point not found. No changes made.")

    s = s.replace(marker, endpoint + marker, 1)
    p.write_text(s, encoding="utf-8")
    print("Eligible analyst endpoint added.")
else:
    print("Endpoint already exists.")
