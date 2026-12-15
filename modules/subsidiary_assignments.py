from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import get_db
from models import (
    User,
    Organization,
    OrganizationUserAssignment,
    Subsidiary,
    SubsidiaryUserAssignment,
    SubsidiaryAssignmentAudit,
)
from modules.auth import get_current_user
from services.permission_service import has_permission


router = APIRouter(
    prefix="/api/v1/organizations/{organization_id}/subsidiaries/{subsidiary_id}/assignments",
    tags=["Subsidiary Analyst Assignments"],
)

PLATFORM_ROLES = {"platform_super_admin", "platform_admin"}


class AssignmentCreate(BaseModel):
    user_id: int


class AssignmentStatusUpdate(BaseModel):
    is_active: bool


class AssignmentResponse(BaseModel):
    id: int
    user_id: int
    subsidiary_id: int
    organization_id: int
    assigned_by: int | None
    is_active: bool

    class Config:
        orm_mode = True


class AssignmentHistoryResponse(BaseModel):
    id: int
    assignment_id: int | None
    organization_id: int
    subsidiary_id: int
    assigned_user_id: int | None
    performed_by: int | None
    event_type: str
    details: str | None
    created_at: object

    class Config:
        orm_mode = True


def role_names(user):
    return {role.name.lower() for role in user.roles}


def authorize_manager(db, user, organization_id, permission):
    if not user.is_active:
        raise HTTPException(401, "Account is inactive.")

    roles = role_names(user)

    if roles.intersection(PLATFORM_ROLES):
        return

    if not has_permission(user, permission):
        raise HTTPException(403, "Missing required permission: " + permission)

    if "grc_manager" not in roles:
        raise HTTPException(403, "Only an authorized GRC Manager or Platform Admin can manage subsidiary assignments.")

    org_assignment = db.query(OrganizationUserAssignment).filter(
        OrganizationUserAssignment.user_id == user.id,
        OrganizationUserAssignment.organization_id == organization_id,
        OrganizationUserAssignment.is_active.is_(True),
    ).first()

    if not org_assignment:
        raise HTTPException(403, "You are not assigned to this parent organization.")


def validate_scope(db, organization_id, subsidiary_id):
    organization = db.query(Organization).filter(
        Organization.id == organization_id,
        Organization.is_active.is_(True),
    ).first()

    if not organization:
        raise HTTPException(404, "Active organization not found.")

    subsidiary = db.query(Subsidiary).filter(
        Subsidiary.id == subsidiary_id,
        Subsidiary.organization_id == organization_id,
        Subsidiary.is_active.is_(True),
    ).first()

    if not subsidiary:
        raise HTTPException(404, "Active subsidiary not found.")

    return subsidiary


def validate_analyst(db, organization_id, user_id):
    analyst = db.query(User).filter(
        User.id == user_id,
        User.is_active.is_(True),
    ).first()

    if not analyst:
        raise HTTPException(404, "Active analyst account not found.")

    if "grc_analyst" not in role_names(analyst):
        raise HTTPException(400, "The selected user does not have the GRC Analyst role.")

    org_assignment = db.query(OrganizationUserAssignment).filter(
        OrganizationUserAssignment.user_id == user_id,
        OrganizationUserAssignment.organization_id == organization_id,
        OrganizationUserAssignment.is_active.is_(True),
    ).first()

    if not org_assignment:
        raise HTTPException(
            400,
            "Assign this analyst to the parent organization before assigning subsidiaries.",
        )

    return analyst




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

@router.post("/", response_model=AssignmentResponse)
def assign_analyst(
    organization_id: int,
    subsidiary_id: int,
    payload: AssignmentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    authorize_manager(db, current_user, organization_id, "subsidiaries.manage")
    validate_scope(db, organization_id, subsidiary_id)
    validate_analyst(db, organization_id, payload.user_id)

    assignment = db.query(SubsidiaryUserAssignment).filter(
        SubsidiaryUserAssignment.user_id == payload.user_id,
        SubsidiaryUserAssignment.subsidiary_id == subsidiary_id,
    ).first()

    event = "assigned"

    if assignment:
        if assignment.is_active:
            raise HTTPException(409, "This analyst is already assigned to this subsidiary.")

        assignment.is_active = True
        assignment.assigned_by = current_user.id
        event = "reactivated"
    else:
        assignment = SubsidiaryUserAssignment(
            user_id=payload.user_id,
            subsidiary_id=subsidiary_id,
            organization_id=organization_id,
            assigned_by=current_user.id,
            is_active=True,
        )
        db.add(assignment)
        db.flush()

    db.add(SubsidiaryAssignmentAudit(
        assignment_id=assignment.id,
        organization_id=organization_id,
        subsidiary_id=subsidiary_id,
        assigned_user_id=payload.user_id,
        performed_by=current_user.id,
        event_type=event,
        details="Analyst subsidiary assignment " + event + ".",
    ))

    db.commit()
    db.refresh(assignment)
    return assignment


@router.get("/", response_model=list[AssignmentResponse])
def list_assignments(
    organization_id: int,
    subsidiary_id: int,
    include_inactive: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    authorize_manager(db, current_user, organization_id, "subsidiaries.view")
    validate_scope(db, organization_id, subsidiary_id)

    query = db.query(SubsidiaryUserAssignment).filter(
        SubsidiaryUserAssignment.organization_id == organization_id,
        SubsidiaryUserAssignment.subsidiary_id == subsidiary_id,
    )

    if not include_inactive:
        query = query.filter(SubsidiaryUserAssignment.is_active.is_(True))

    return query.order_by(SubsidiaryUserAssignment.assigned_at.desc()).all()


@router.patch("/{assignment_id}", response_model=AssignmentResponse)
def update_assignment_status(
    organization_id: int,
    subsidiary_id: int,
    assignment_id: int,
    payload: AssignmentStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    authorize_manager(db, current_user, organization_id, "subsidiaries.manage")
    validate_scope(db, organization_id, subsidiary_id)

    assignment = db.query(SubsidiaryUserAssignment).filter(
        SubsidiaryUserAssignment.id == assignment_id,
        SubsidiaryUserAssignment.organization_id == organization_id,
        SubsidiaryUserAssignment.subsidiary_id == subsidiary_id,
    ).first()

    if not assignment:
        raise HTTPException(404, "Assignment not found.")

    if assignment.is_active == payload.is_active:
        return assignment

    assignment.is_active = payload.is_active

    event = "activated" if payload.is_active else "deactivated"

    db.add(SubsidiaryAssignmentAudit(
        assignment_id=assignment.id,
        organization_id=organization_id,
        subsidiary_id=subsidiary_id,
        assigned_user_id=assignment.user_id,
        performed_by=current_user.id,
        event_type=event,
        details="Analyst subsidiary assignment " + event + ".",
    ))

    db.commit()
    db.refresh(assignment)
    return assignment


@router.get("/history/", response_model=list[AssignmentHistoryResponse])
def assignment_history(
    organization_id: int,
    subsidiary_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    authorize_manager(db, current_user, organization_id, "subsidiaries.view")
    validate_scope(db, organization_id, subsidiary_id)

    return db.query(SubsidiaryAssignmentAudit).filter(
        SubsidiaryAssignmentAudit.organization_id == organization_id,
        SubsidiaryAssignmentAudit.subsidiary_id == subsidiary_id,
    ).order_by(SubsidiaryAssignmentAudit.created_at.desc()).all()
