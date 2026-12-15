
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from database import get_db
from models import User, Organization, OrganizationRegion
from schemas.organization_region import (
    OrganizationRegionCreate,
    OrganizationRegionUpdate,
    OrganizationRegionResponse,
)
from services.permission_service import require_permission


router = APIRouter(
    prefix="/api/v1/organizations/{organization_id}/regions",
    tags=["Organization Region Management"],
)


def get_parent_organization(db: Session, organization_id: int):
    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()

    if organization is None:
        raise HTTPException(404, "Organisation not found.")

    if not organization.is_active:
        raise HTTPException(400, "Organisation is inactive.")

    return organization


@router.post(
    "/",
    response_model=OrganizationRegionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_region(
    organization_id: int,
    request: OrganizationRegionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("organizations.update")
    ),
):
    get_parent_organization(db, organization_id)

    region = OrganizationRegion(
        organization_id=organization_id,
        region_code=request.region_code,
        region_name=request.region_name,
        is_active=True,
    )

    try:
        db.add(region)
        db.commit()
        db.refresh(region)
        return region
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "This region code already exists for this organisation.",
        )


@router.get(
    "/",
    response_model=list[OrganizationRegionResponse],
)
def list_regions(
    organization_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("organizations.view")
    ),
):
    get_parent_organization(db, organization_id)

    return (
        db.query(OrganizationRegion)
        .filter(
            OrganizationRegion.organization_id == organization_id
        )
        .order_by(OrganizationRegion.id.asc())
        .all()
    )


@router.put(
    "/{region_id}",
    response_model=OrganizationRegionResponse,
)
def update_region(
    organization_id: int,
    region_id: int,
    request: OrganizationRegionUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("organizations.update")
    ),
):
    region = db.query(OrganizationRegion).filter(
        OrganizationRegion.id == region_id,
        OrganizationRegion.organization_id == organization_id,
    ).first()

    if region is None:
        raise HTTPException(404, "Region not found.")

    changes = request.model_dump(exclude_unset=True)

    for field, value in changes.items():
        if value is not None:
            setattr(region, field, value)

    try:
        db.commit()
        db.refresh(region)
        return region
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "This region code already exists for this organisation.",
        )


@router.patch(
    "/{region_id}/status",
    response_model=OrganizationRegionResponse,
)
def update_region_status(
    organization_id: int,
    region_id: int,
    is_active: bool,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("organizations.update")
    ),
):
    region = db.query(OrganizationRegion).filter(
        OrganizationRegion.id == region_id,
        OrganizationRegion.organization_id == organization_id,
    ).first()

    if region is None:
        raise HTTPException(404, "Region not found.")

    region.is_active = is_active

    db.commit()
    db.refresh(region)
    return region
