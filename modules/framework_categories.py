
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from database import get_db
from models import (
    User,
    Framework,
    FrameworkVersion,
    FrameworkCategory,
)
from schemas.framework_category import (
    FrameworkCategoryCreate,
    FrameworkCategoryUpdate,
    FrameworkCategoryStatusUpdate,
    FrameworkCategoryResponse,
)
from services.permission_service import require_permission
from services.organization_access_service import (
    require_organization_access,
)


router = APIRouter(
    prefix="/api/v1/frameworks",
    tags=["Framework Categories"],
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


def get_category_or_404(db: Session, category_id: int):
    category = (
        db.query(FrameworkCategory)
        .filter(FrameworkCategory.id == category_id)
        .first()
    )

    if not category:
        raise HTTPException(404, "Framework category not found.")

    return category


def check_framework_access(
    db: Session,
    user: User,
    framework: Framework,
):
    # Shared frameworks are accessible through framework permissions.
    if framework.organization_id is None:
        return

    require_organization_access(
        db,
        user,
        framework.organization_id,
    )


def get_authorized_version(
    db: Session,
    user: User,
    framework_id: int,
    version_id: int,
):
    framework = get_framework_or_404(db, framework_id)
    version = get_version_or_404(db, version_id)

    if version.framework_id != framework_id:
        raise HTTPException(
            400,
            "Framework version does not belong to this framework.",
        )

    check_framework_access(db, user, framework)

    return framework, version


def validate_parent(
    db: Session,
    version_id: int,
    parent_category_id: int | None,
    current_category_id: int | None = None,
):
    if parent_category_id is None:
        return

    parent = get_category_or_404(db, parent_category_id)

    if parent.framework_version_id != version_id:
        raise HTTPException(
            400,
            "Parent category must belong to the same framework version.",
        )

    if current_category_id == parent_category_id:
        raise HTTPException(
            400,
            "A category cannot be its own parent.",
        )


@router.post(
    "/{framework_id}/versions/{version_id}/categories/",
    response_model=FrameworkCategoryResponse,
    status_code=201,
)
def create_category(
    framework_id: int,
    version_id: int,
    request: FrameworkCategoryCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.manage")
    ),
):
    framework, version = get_authorized_version(
        db,
        current_user,
        framework_id,
        version_id,
    )

    if not framework.is_active:
        raise HTTPException(
            400,
            "Cannot add categories to an inactive framework.",
        )

    if not version.is_active:
        raise HTTPException(
            400,
            "Cannot add categories to an inactive framework version.",
        )

    validate_parent(
        db,
        version_id,
        request.parent_category_id,
    )

    category = FrameworkCategory(
        framework_version_id=version_id,
        parent_category_id=request.parent_category_id,
        category_code=request.category_code,
        name=request.name,
        description=request.description,
        display_order=request.display_order,
    )

    try:
        db.add(category)
        db.commit()
        db.refresh(category)
        return category

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "A category with this code already exists in this framework version.",
        )


@router.get(
    "/{framework_id}/versions/{version_id}/categories/",
    response_model=list[FrameworkCategoryResponse],
)
def list_categories(
    framework_id: int,
    version_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.view")
    ),
):
    get_authorized_version(
        db,
        current_user,
        framework_id,
        version_id,
    )

    return (
        db.query(FrameworkCategory)
        .filter(
            FrameworkCategory.framework_version_id == version_id
        )
        .order_by(
            FrameworkCategory.display_order.asc(),
            FrameworkCategory.id.asc(),
        )
        .all()
    )


@router.put(
    "/{framework_id}/versions/{version_id}/categories/{category_id}",
    response_model=FrameworkCategoryResponse,
)
def update_category(
    framework_id: int,
    version_id: int,
    category_id: int,
    request: FrameworkCategoryUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.manage")
    ),
):
    framework, version = get_authorized_version(
        db,
        current_user,
        framework_id,
        version_id,
    )

    if not framework.is_active or not version.is_active:
        raise HTTPException(
            400,
            "Cannot update categories under an inactive framework or version.",
        )

    category = get_category_or_404(db, category_id)

    if category.framework_version_id != version_id:
        raise HTTPException(
            404,
            "Category not found in this framework version.",
        )

    updates = request.model_dump(exclude_unset=True)

    if "parent_category_id" in updates:
        validate_parent(
            db,
            version_id,
            updates["parent_category_id"],
            current_category_id=category_id,
        )

    for field, value in updates.items():
        setattr(category, field, value)

    try:
        db.commit()
        db.refresh(category)
        return category

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "Category update conflicts with existing data.",
        )


@router.patch(
    "/{framework_id}/versions/{version_id}/categories/{category_id}/status",
    response_model=FrameworkCategoryResponse,
)
def update_category_status(
    framework_id: int,
    version_id: int,
    category_id: int,
    request: FrameworkCategoryStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.manage")
    ),
):
    framework, version = get_authorized_version(
        db,
        current_user,
        framework_id,
        version_id,
    )

    if not framework.is_active and request.is_active:
        raise HTTPException(
            400,
            "Cannot activate a category under an inactive framework.",
        )

    if not version.is_active and request.is_active:
        raise HTTPException(
            400,
            "Cannot activate a category under an inactive framework version.",
        )

    category = get_category_or_404(db, category_id)

    if category.framework_version_id != version_id:
        raise HTTPException(
            404,
            "Category not found in this framework version.",
        )

    category.is_active = request.is_active

    db.commit()
    db.refresh(category)

    return category
