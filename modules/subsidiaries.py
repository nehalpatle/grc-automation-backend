
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from database import get_db
from models import (
    User, Organization, OrganizationRegion, Subsidiary,
    SubsidiaryUserAssignment,
)
from services.organization_access_service import (
    require_organization_access,
    get_user_role_names,
    is_platform_admin,
)
from schemas.subsidiary import (
    SubsidiaryCreate,
    SubsidiaryUpdate,
    SubsidiaryResponse,
)
from services.permission_service import require_permission


router = APIRouter(
    prefix="/api/v1/organizations/{organization_id}/subsidiaries",
    tags=["Subsidiary Management"],
)


def ensure_subsidiary_access(db, user, organization_id, subsidiary_id):
    require_organization_access(db, user, organization_id)

    roles = {name.lower() for name in get_user_role_names(user)}

    # Platform administrators and GRC Managers retain parent-level access.
    if is_platform_admin(user) or "grc_manager" in roles:
        return

    # Analysts must have an explicit active subsidiary assignment.
    if "grc_analyst" in roles:
        assignment = db.query(SubsidiaryUserAssignment).filter(
            SubsidiaryUserAssignment.user_id == user.id,
            SubsidiaryUserAssignment.organization_id == organization_id,
            SubsidiaryUserAssignment.subsidiary_id == subsidiary_id,
            SubsidiaryUserAssignment.is_active.is_(True),
        ).first()

        if not assignment:
            raise HTTPException(
                404,
                "Subsidiary not found or you are not assigned to it.",
            )


def ensure_subsidiary_management_access(db, user, organization_id):
    require_organization_access(db, user, organization_id)

    roles = {name.lower() for name in get_user_role_names(user)}

    if not is_platform_admin(user) and "grc_manager" not in roles:
        raise HTTPException(
            403,
            "Only a GRC Manager or Platform Admin can manage subsidiaries.",
        )


def validate_organization(db: Session, organization_id: int):
    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()

    if organization is None:
        raise HTTPException(404, "Organisation not found.")

    if not organization.is_active:
        raise HTTPException(400, "Organisation is inactive.")

    return organization


def validate_region(
    db: Session,
    organization_id: int,
    region_id: int,
):
    region = db.query(OrganizationRegion).filter(
        OrganizationRegion.id == region_id,
        OrganizationRegion.organization_id == organization_id,
    ).first()

    if region is None:
        raise HTTPException(
            400,
            "The selected region does not belong to this organisation.",
        )

    if not region.is_active:
        raise HTTPException(400, "The selected region is inactive.")

    return region


@router.post(
    "/",
    response_model=SubsidiaryResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_subsidiary(
    organization_id: int,
    request: SubsidiaryCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("subsidiaries.manage")
    ),
):
    ensure_subsidiary_management_access(db, current_user, organization_id)
    validate_organization(db, organization_id)

    validate_region(
        db,
        organization_id,
        request.region_id,
    )

    subsidiary = Subsidiary(
        organization_id=organization_id,
        subsidiary_code=request.subsidiary_code,
        name=request.name,
        region_id=request.region_id,
        industry=request.industry,
        website=str(request.website) if request.website else None,
        description=request.description,
        is_active=True,
    )

    try:
        db.add(subsidiary)
        db.commit()
        db.refresh(subsidiary)
        return subsidiary

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "This subsidiary code already exists in this organisation.",
        )


@router.get(
    "/",
    response_model=list[SubsidiaryResponse],
)
def list_subsidiaries(
    organization_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("subsidiaries.view")
    ),
):
    validate_organization(db, organization_id)
    require_organization_access(db, current_user, organization_id)

    query = db.query(Subsidiary).filter(
        Subsidiary.organization_id == organization_id
    )

    roles = {name.lower() for name in get_user_role_names(current_user)}

    if (
        "grc_analyst" in roles
        and "grc_manager" not in roles
        and not is_platform_admin(current_user)
    ):
        assigned_ids = db.query(
            SubsidiaryUserAssignment.subsidiary_id
        ).filter(
            SubsidiaryUserAssignment.user_id == current_user.id,
            SubsidiaryUserAssignment.organization_id == organization_id,
            SubsidiaryUserAssignment.is_active.is_(True),
        )

        query = query.filter(Subsidiary.id.in_(assigned_ids))

    return query.order_by(Subsidiary.id.asc()).all()


@router.get(
    "/{subsidiary_id}",
    response_model=SubsidiaryResponse,
)
def get_subsidiary(
    organization_id: int,
    subsidiary_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("subsidiaries.view")
    ),
):
    subsidiary = db.query(Subsidiary).filter(
        Subsidiary.id == subsidiary_id,
        Subsidiary.organization_id == organization_id,
    ).first()

    if subsidiary is None:
        raise HTTPException(404, "Subsidiary not found.")

    ensure_subsidiary_access(
        db, current_user, organization_id, subsidiary_id
    )
    return subsidiary


@router.put(
    "/{subsidiary_id}",
    response_model=SubsidiaryResponse,
)
def update_subsidiary(
    organization_id: int,
    subsidiary_id: int,
    request: SubsidiaryUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("subsidiaries.manage")
    ),
):
    ensure_subsidiary_management_access(db, current_user, organization_id)
    subsidiary = db.query(Subsidiary).filter(
        Subsidiary.id == subsidiary_id,
        Subsidiary.organization_id == organization_id,
    ).first()

    if subsidiary is None:
        raise HTTPException(404, "Subsidiary not found.")

    changes = request.model_dump(exclude_unset=True)

    if "region_id" in changes and changes["region_id"] is not None:
        validate_region(
            db,
            organization_id,
            changes["region_id"],
        )

    if "website" in changes and changes["website"] is not None:
        changes["website"] = str(changes["website"])

    for field, value in changes.items():
        if value is not None:
            setattr(subsidiary, field, value)

    try:
        db.commit()
        db.refresh(subsidiary)
        return subsidiary

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "This subsidiary code already exists in this organisation.",
        )


@router.patch(
    "/{subsidiary_id}/status",
    response_model=SubsidiaryResponse,
)
def update_subsidiary_status(
    organization_id: int,
    subsidiary_id: int,
    is_active: bool,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("subsidiaries.manage")
    ),
):
    ensure_subsidiary_management_access(db, current_user, organization_id)
    subsidiary = db.query(Subsidiary).filter(
        Subsidiary.id == subsidiary_id,
        Subsidiary.organization_id == organization_id,
    ).first()

    if subsidiary is None:
        raise HTTPException(404, "Subsidiary not found.")

    subsidiary.is_active = is_active

    db.commit()
    db.refresh(subsidiary)

    return subsidiary
