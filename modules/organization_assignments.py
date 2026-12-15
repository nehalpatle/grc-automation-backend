
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from database import get_db
from models import (
    User,
    Role,
    Organization,
    OrganizationUserAssignment,
)
from services.permission_service import require_permission


router = APIRouter(
    prefix="/api/v1/organizations",
    tags=["Organization User Assignments"],
)


PLATFORM_ROLES = {
    "platform_super_admin",
    "platform_admin",
}

ASSIGNABLE_ROLES = {
    "grc_manager",
    "grc_analyst",
    "reviewer",
    "viewer",
}


class OrganizationAssignmentCreate(BaseModel):
    user_id: int


class OrganizationAssignmentStatusUpdate(BaseModel):
    is_active: bool


class OrganizationAssignmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    organization_id: int
    assigned_by: int | None
    is_active: bool
    assigned_at: datetime


def get_user_role_names(user: User) -> set[str]:
    return {role.name for role in user.roles}


def is_platform_admin(user: User) -> bool:
    return bool(
        get_user_role_names(user).intersection(PLATFORM_ROLES)
    )


def get_organization_or_404(
    db: Session,
    organization_id: int,
):
    organization = (
        db.query(Organization)
        .filter(
            Organization.id == organization_id,
            Organization.is_active.is_(True),
        )
        .first()
    )

    if not organization:
        raise HTTPException(
            status_code=404,
            detail="Active organisation not found.",
        )

    return organization


def ensure_organization_access(
    db: Session,
    user: User,
    organization_id: int,
):
    if is_platform_admin(user):
        return

    role_names = get_user_role_names(user)

    if "grc_manager" not in role_names:
        raise HTTPException(
            status_code=403,
            detail="You are not authorised to manage organisation assignments.",
        )

    assignment = (
        db.query(OrganizationUserAssignment)
        .filter(
            OrganizationUserAssignment.user_id == user.id,
            OrganizationUserAssignment.organization_id == organization_id,
            OrganizationUserAssignment.is_active.is_(True),
        )
        .first()
    )

    if not assignment:
        raise HTTPException(
            status_code=403,
            detail="You are not assigned to this organisation.",
        )


def get_assignment_or_404(
    db: Session,
    organization_id: int,
    assignment_id: int,
):
    assignment = (
        db.query(OrganizationUserAssignment)
        .filter(
            OrganizationUserAssignment.id == assignment_id,
            OrganizationUserAssignment.organization_id == organization_id,
        )
        .first()
    )

    if not assignment:
        raise HTTPException(
            status_code=404,
            detail="Organisation assignment not found.",
        )

    return assignment


def validate_assignable_user(user: User):
    if not user.is_active:
        raise HTTPException(
            status_code=400,
            detail="Cannot assign an inactive user.",
        )

    role_names = get_user_role_names(user)

    if role_names.intersection(PLATFORM_ROLES):
        raise HTTPException(
            status_code=400,
            detail="Platform administrators cannot receive organisation assignments.",
        )

    if not role_names.intersection(ASSIGNABLE_ROLES):
        raise HTTPException(
            status_code=400,
            detail="User does not have an eligible organisation-level role.",
        )


def validate_assignment_target(
    current_user: User,
    target_user: User,
):
    current_roles = get_user_role_names(current_user)
    target_roles = get_user_role_names(target_user)

    if target_roles.intersection(PLATFORM_ROLES):
        raise HTTPException(
            status_code=403,
            detail="Platform-level roles cannot be assigned through this API.",
        )

    if "grc_manager" in current_roles and not is_platform_admin(current_user):
        allowed_roles = {
            "grc_analyst",
            "reviewer",
            "viewer",
        }

        if not target_roles.intersection(allowed_roles):
            raise HTTPException(
                status_code=403,
                detail="GRC Managers can assign analysts, reviewers and viewers only.",
            )


# --------------------------------------------------
# CREATE ORGANISATION ASSIGNMENT
# --------------------------------------------------

@router.post(
    "/{organization_id}/assignments/",
    response_model=OrganizationAssignmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_organization_assignment(
    organization_id: int,
    request: OrganizationAssignmentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("organizations.update")
    ),
):
    get_organization_or_404(db, organization_id)

    ensure_organization_access(
        db,
        current_user,
        organization_id,
    )

    target_user = (
        db.query(User)
        .filter(User.id == request.user_id)
        .first()
    )

    if not target_user:
        raise HTTPException(
            status_code=404,
            detail="User not found.",
        )

    validate_assignable_user(target_user)

    validate_assignment_target(
        current_user,
        target_user,
    )

    existing = (
        db.query(OrganizationUserAssignment)
        .filter(
            OrganizationUserAssignment.user_id == request.user_id,
            OrganizationUserAssignment.organization_id == organization_id,
        )
        .first()
    )

    if existing:
        if existing.is_active:
            raise HTTPException(
                status_code=409,
                detail="User is already assigned to this organisation.",
            )

        existing.is_active = True
        existing.assigned_by = current_user.id

        db.commit()
        db.refresh(existing)

        return existing

    assignment = OrganizationUserAssignment(
        user_id=request.user_id,
        organization_id=organization_id,
        assigned_by=current_user.id,
        is_active=True,
    )

    try:
        db.add(assignment)
        db.commit()
        db.refresh(assignment)

        return assignment

    except IntegrityError:
        db.rollback()

        raise HTTPException(
            status_code=409,
            detail="Unable to create organisation assignment.",
        )


# --------------------------------------------------
# LIST ORGANISATION ASSIGNMENTS
# --------------------------------------------------

@router.get(
    "/{organization_id}/assignments/",
    response_model=list[OrganizationAssignmentResponse],
)
def list_organization_assignments(
    organization_id: int,
    include_inactive: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("organizations.view")
    ),
):
    get_organization_or_404(db, organization_id)

    ensure_organization_access(
        db,
        current_user,
        organization_id,
    )

    query = db.query(OrganizationUserAssignment).filter(
        OrganizationUserAssignment.organization_id == organization_id
    )

    if not include_inactive:
        query = query.filter(
            OrganizationUserAssignment.is_active.is_(True)
        )

    return query.order_by(
        OrganizationUserAssignment.id.asc()
    ).all()


# --------------------------------------------------
# ACTIVATE OR DEACTIVATE ASSIGNMENT
# --------------------------------------------------

@router.patch(
    "/{organization_id}/assignments/{assignment_id}",
    response_model=OrganizationAssignmentResponse,
)
def update_organization_assignment(
    organization_id: int,
    assignment_id: int,
    request: OrganizationAssignmentStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("organizations.update")
    ),
):
    get_organization_or_404(db, organization_id)

    ensure_organization_access(
        db,
        current_user,
        organization_id,
    )

    assignment = get_assignment_or_404(
        db,
        organization_id,
        assignment_id,
    )

    if request.is_active:
        target_user = (
            db.query(User)
            .filter(User.id == assignment.user_id)
            .first()
        )

        if not target_user:
            raise HTTPException(
                status_code=404,
                detail="Assigned user no longer exists.",
            )

        validate_assignable_user(target_user)

    assignment.is_active = request.is_active

    db.commit()
    db.refresh(assignment)

    return assignment


# --------------------------------------------------
# REMOVE ASSIGNMENT
# Soft deletion preserves the assignment record.
# --------------------------------------------------

@router.delete(
    "/{organization_id}/assignments/{assignment_id}",
    response_model=OrganizationAssignmentResponse,
)
def remove_organization_assignment(
    organization_id: int,
    assignment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("organizations.update")
    ),
):
    get_organization_or_404(db, organization_id)

    ensure_organization_access(
        db,
        current_user,
        organization_id,
    )

    assignment = get_assignment_or_404(
        db,
        organization_id,
        assignment_id,
    )

    assignment.is_active = False

    db.commit()
    db.refresh(assignment)

    return assignment
