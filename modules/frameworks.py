
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from database import get_db
from models import User, Framework, Organization
from schemas.framework import (
    FrameworkCreate,
    FrameworkUpdate,
    FrameworkResponse,
)
from services.permission_service import require_permission
from services.organization_access_service import (
    is_platform_admin,
    require_organization_access,
)

router = APIRouter(
    prefix="/api/v1/frameworks",
    tags=["Framework Library"],
)


def validate_organization(db: Session, organization_id: int | None):
    if organization_id is None:
        return

    organization = db.query(Organization).filter(
        Organization.id == organization_id,
        Organization.is_active.is_(True),
    ).first()

    if not organization:
        raise HTTPException(
            status_code=404,
            detail="Active organisation not found.",
        )


def check_framework_access(
    db: Session,
    user: User,
    framework: Framework,
    manage: bool = False,
):
    if framework.organization_id is None:
        if manage and not is_platform_admin(user):
            raise HTTPException(
                status_code=403,
                detail="Only platform administrators can modify global frameworks.",
            )
        return

    require_organization_access(
        db,
        user,
        framework.organization_id,
    )


def get_framework_or_404(db: Session, framework_id: int):
    framework = db.query(Framework).filter(
        Framework.id == framework_id
    ).first()

    if not framework:
        raise HTTPException(
            status_code=404,
            detail="Framework not found.",
        )

    return framework


@router.post(
    "/",
    response_model=FrameworkResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_framework(
    request: FrameworkCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("frameworks.manage")),
):
    validate_organization(db, request.organization_id)

    if request.organization_id is None:
        if not is_platform_admin(current_user):
            raise HTTPException(
                status_code=403,
                detail="Only platform administrators can create global frameworks.",
            )
    else:
        require_organization_access(
            db,
            current_user,
            request.organization_id,
        )

    framework = Framework(
        organization_id=request.organization_id,
        framework_code=request.framework_code,
        name=request.name,
        description=request.description,
        framework_type=request.framework_type,
        issuing_authority=request.issuing_authority,
        official_website=(
            str(request.official_website)
            if request.official_website else None
        ),
        is_custom=request.is_custom,
        created_by=current_user.id,
    )

    try:
        db.add(framework)
        db.commit()
        db.refresh(framework)
        return framework

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A framework with this code already exists in this scope.",
        )


@router.get("/", response_model=list[FrameworkResponse])
def list_frameworks(
    organization_id: int | None = None,
    include_shared: bool = True,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("frameworks.view")),
):
    query = db.query(Framework)

    if organization_id is None:
        query = query.filter(Framework.organization_id.is_(None))
    else:
        validate_organization(db, organization_id)
        require_organization_access(
            db,
            current_user,
            organization_id,
        )

        if include_shared:
            query = query.filter(
                (Framework.organization_id == organization_id)
                | (Framework.organization_id.is_(None))
            )
        else:
            query = query.filter(
                Framework.organization_id == organization_id
            )

    return query.order_by(Framework.id.asc()).all()


@router.get("/{framework_id}", response_model=FrameworkResponse)
def get_framework(
    framework_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("frameworks.view")),
):
    framework = get_framework_or_404(db, framework_id)
    check_framework_access(db, current_user, framework)
    return framework


@router.put("/{framework_id}", response_model=FrameworkResponse)
def update_framework(
    framework_id: int,
    request: FrameworkUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("frameworks.manage")),
):
    framework = get_framework_or_404(db, framework_id)
    check_framework_access(
        db,
        current_user,
        framework,
        manage=True,
    )

    changes = request.model_dump(exclude_unset=True)
    changes.pop("organization_id", None)

    for field, value in changes.items():
        if value is not None:
            if field == "official_website":
                value = str(value)
            setattr(framework, field, value)

    db.commit()
    db.refresh(framework)
    return framework


@router.patch("/{framework_id}/status", response_model=FrameworkResponse)
def update_framework_status(
    framework_id: int,
    is_active: bool,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("frameworks.manage")),
):
    framework = get_framework_or_404(db, framework_id)
    check_framework_access(
        db,
        current_user,
        framework,
        manage=True,
    )

    framework.is_active = is_active

    db.commit()
    db.refresh(framework)
    return framework
