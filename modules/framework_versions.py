
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from database import get_db
from models import User, Framework, FrameworkVersion
from schemas.framework_version import (
    FrameworkVersionCreate,
    FrameworkVersionUpdate,
    FrameworkVersionStatusUpdate,
    FrameworkVersionResponse,
)
from services.permission_service import require_permission
from services.organization_access_service import (
    is_platform_admin,
    require_organization_access,
)


router = APIRouter(
    prefix="/api/v1/frameworks",
    tags=["Framework Versions"],
)


def get_framework_or_404(db: Session, framework_id: int):
    framework = (
        db.query(Framework)
        .filter(Framework.id == framework_id)
        .first()
    )

    if not framework:
        raise HTTPException(404, "Framework not found.")

    return framework


def get_version_or_404(db: Session, version_id: int):
    version = (
        db.query(FrameworkVersion)
        .filter(FrameworkVersion.id == version_id)
        .first()
    )

    if not version:
        raise HTTPException(404, "Framework version not found.")

    return version


def check_framework_access(db: Session, user: User, framework: Framework):
    if framework.organization_id is None:
        return

    require_organization_access(
        db,
        user,
        framework.organization_id,
    )


def validate_dates(effective_date, retirement_date):
    if (
        effective_date
        and retirement_date
        and retirement_date < effective_date
    ):
        raise HTTPException(
            status_code=422,
            detail="Retirement date cannot precede effective date.",
        )


def set_current_version(
    db: Session,
    framework_id: int,
    version_id: int,
):
    db.query(FrameworkVersion).filter(
        FrameworkVersion.framework_id == framework_id,
        FrameworkVersion.id != version_id,
    ).update(
        {"is_current": False},
        synchronize_session=False,
    )


@router.post(
    "/{framework_id}/versions/",
    response_model=FrameworkVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_framework_version(
    framework_id: int,
    payload: FrameworkVersionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.manage")
    ),
):
    framework = get_framework_or_404(db, framework_id)

    if not framework.is_active:
        raise HTTPException(400, "Cannot add a version to an inactive framework.")

    check_framework_access(db, current_user, framework)

    validate_dates(
        payload.effective_date,
        payload.retirement_date,
    )

    version = FrameworkVersion(
        framework_id=framework_id,
        version_code=payload.version_code,
        version_name=payload.version_name,
        publication_date=payload.publication_date,
        effective_date=payload.effective_date,
        retirement_date=payload.retirement_date,
        description=payload.description,
        is_current=payload.is_current,
        is_active=True,
        created_by=current_user.id,
    )

    try:
        db.add(version)
        db.flush()

        if payload.is_current:
            set_current_version(
                db,
                framework_id,
                version.id,
            )

        db.commit()
        db.refresh(version)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "A version with this code already exists for this framework.",
        )

    return version


@router.get(
    "/{framework_id}/versions/",
    response_model=list[FrameworkVersionResponse],
)
def list_framework_versions(
    framework_id: int,
    include_inactive: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.view")
    ),
):
    framework = get_framework_or_404(db, framework_id)

    check_framework_access(db, current_user, framework)

    query = db.query(FrameworkVersion).filter(
        FrameworkVersion.framework_id == framework_id
    )

    if not include_inactive:
        query = query.filter(
            FrameworkVersion.is_active.is_(True)
        )

    return query.order_by(
        FrameworkVersion.created_at.desc()
    ).all()


@router.get(
    "/versions/{version_id}",
    response_model=FrameworkVersionResponse,
)
def get_framework_version(
    version_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.view")
    ),
):
    version = get_version_or_404(db, version_id)
    framework = get_framework_or_404(db, version.framework_id)

    check_framework_access(db, current_user, framework)

    return version


@router.put(
    "/versions/{version_id}",
    response_model=FrameworkVersionResponse,
)
def update_framework_version(
    version_id: int,
    payload: FrameworkVersionUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.manage")
    ),
):
    version = get_version_or_404(db, version_id)
    framework = get_framework_or_404(db, version.framework_id)

    if not framework.is_active:
        raise HTTPException(400, "Cannot update a version of an inactive framework.")

    check_framework_access(db, current_user, framework)

    update_data = payload.model_dump(exclude_unset=True)

    effective_date = update_data.get(
        "effective_date",
        version.effective_date,
    )
    retirement_date = update_data.get(
        "retirement_date",
        version.retirement_date,
    )

    validate_dates(effective_date, retirement_date)

    if update_data.get("is_current") is True and not version.is_active:
        raise HTTPException(
            400,
            "An inactive version cannot be marked as current.",
        )

    for field, value in update_data.items():
        setattr(version, field, value)

    try:
        if version.is_current:
            set_current_version(
                db,
                version.framework_id,
                version.id,
            )

        db.commit()
        db.refresh(version)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "The framework version update conflicts with existing data.",
        )

    return version


@router.patch(
    "/versions/{version_id}/status",
    response_model=FrameworkVersionResponse,
)
def update_framework_version_status(
    version_id: int,
    payload: FrameworkVersionStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.manage")
    ),
):
    version = get_version_or_404(db, version_id)
    framework = get_framework_or_404(db, version.framework_id)

    check_framework_access(db, current_user, framework)

    if not framework.is_active and payload.is_active:
        raise HTTPException(
            400,
            "Cannot activate a version of an inactive framework.",
        )

    version.is_active = payload.is_active

    if not payload.is_active:
        version.is_current = False

    db.commit()
    db.refresh(version)

    return version
