
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from sqlalchemy import func

from database import get_db
from models import (
    User,
    Organization,
    OrganizationUserAssignment,
    Assessment,
)
from sqlalchemy import or_
from schemas.organization import (
    OrganizationCreate,
    OrganizationUpdate,
    OrganizationResponse,
)
from services.permission_service import require_permission


router = APIRouter(
    prefix="/api/v1/organizations",
    tags=["Organization Management"],
)


def generate_organization_code(db: Session) -> str:
    last_id = db.query(func.max(Organization.id)).scalar() or 0
    return f"ORG-{last_id + 1:06d}"


@router.post(
    "/",
    response_model=OrganizationResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_organization(
    request: OrganizationCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("organizations.create")
    ),
):
    if "platform_super_admin" not in {
        role.name for role in current_user.roles
    }:
        raise HTTPException(
            status_code=403,
            detail="Only Platform Super Admin can create parent organisations.",
        )

    organization = Organization(
        organization_code=generate_organization_code(db),
        name=request.name.strip(),
        industry=request.industry.strip(),
        guidelines=request.guidelines,
        website=str(request.website) if request.website else None,
        description=request.description,
        is_active=True,
    )

    try:
        db.add(organization)
        db.commit()
        db.refresh(organization)
        return organization
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Organisation ID conflict. Please retry.",
        )


@router.get(
    "/",
    response_model=list[OrganizationResponse],
)
def list_organizations(
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("organizations.view")
    ),
):
    roles = {role.name for role in current_user.roles}
    query = db.query(Organization)

    platform_roles = {"platform_super_admin", "platform_admin"}
    organization_roles = {"grc_manager", "grc_analyst", "viewer"}

    if roles.intersection(platform_roles):
        return query.order_by(Organization.id.asc()).all()

    access_conditions = []

    if roles.intersection(organization_roles):
        assigned_organizations = (
            db.query(OrganizationUserAssignment.organization_id)
            .filter(
                OrganizationUserAssignment.user_id == current_user.id,
                OrganizationUserAssignment.is_active.is_(True),
            )
        )
        access_conditions.append(
            Organization.id.in_(assigned_organizations)
        )

    if "reviewer" in roles:
        reviewer_organizations = (
            db.query(Assessment.organization_id)
            .filter(
                Assessment.assigned_reviewer_id == current_user.id
            )
            .distinct()
        )
        access_conditions.append(
            Organization.id.in_(reviewer_organizations)
        )

    if not access_conditions:
        return []

    return (
        query.filter(
            Organization.is_active.is_(True),
            or_(*access_conditions),
        )
        .order_by(Organization.id.asc())
        .all()
    )
@router.get(
    "/{organization_id}",
    response_model=OrganizationResponse,
)
def get_organization(
    organization_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("organizations.view")
    ),
):
    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()

    if organization is None:
        raise HTTPException(404, "Organisation not found.")

    return organization


@router.put(
    "/{organization_id}",
    response_model=OrganizationResponse,
)
def update_organization(
    organization_id: int,
    request: OrganizationUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("organizations.update")
    ),
):
    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()

    if organization is None:
        raise HTTPException(404, "Organisation not found.")

    changes = request.model_dump(exclude_unset=True)

    for field, value in changes.items():
        if field == "website":
            value = str(value) if value else None
        if isinstance(value, str):
            value = value.strip()
        setattr(organization, field, value)

    db.commit()
    db.refresh(organization)
    return organization


@router.patch(
    "/{organization_id}/status",
    response_model=OrganizationResponse,
)
def update_organization_status(
    organization_id: int,
    is_active: bool,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("organizations.update")
    ),
):
    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()

    if organization is None:
        raise HTTPException(404, "Organisation not found.")

    organization.is_active = is_active

    db.commit()
    db.refresh(organization)
    return organization

