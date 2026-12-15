
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from database import get_db
from models import (
    Framework,
    FrameworkVersion,
    FrameworkCategory,
    FrameworkRequirement,
    FrameworkRequirementAudit,
    User,
)
from schemas.framework_requirement import (
    FrameworkRequirementCreate,
    FrameworkRequirementUpdate,
    FrameworkRequirementValidation,
    FrameworkRequirementStatusUpdate,
    FrameworkRequirementResponse,
)
from services.permission_service import require_permission
from services.organization_access_service import (
    require_organization_access,
)


router = APIRouter(
    prefix="/api/v1/frameworks",
    tags=["Framework Requirements"],
)


# --------------------------------------------------
# HELPER FUNCTIONS
# --------------------------------------------------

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


def get_requirement_or_404(db: Session, requirement_id: int):
    requirement = (
        db.query(FrameworkRequirement)
        .filter(FrameworkRequirement.id == requirement_id)
        .first()
    )

    if not requirement:
        raise HTTPException(404, "Framework requirement not found.")

    return requirement


def validate_framework_version(
    db: Session,
    framework_id: int,
    version_id: int,
    current_user: User,
):
    framework = get_framework_or_404(db, framework_id)
    version = get_version_or_404(db, version_id)

    if version.framework_id != framework_id:
        raise HTTPException(
            400,
            "Framework version does not belong to this framework.",
        )

    if framework.organization_id is not None:
        require_organization_access(
            db,
            current_user,
            framework.organization_id,
        )

    return framework, version


def validate_category(
    db: Session,
    version_id: int,
    category_id: int | None,
):
    if category_id is None:
        return

    category = (
        db.query(FrameworkCategory)
        .filter(FrameworkCategory.id == category_id)
        .first()
    )

    if not category:
        raise HTTPException(404, "Framework category not found.")

    if category.framework_version_id != version_id:
        raise HTTPException(
            400,
            "Category must belong to the same framework version.",
        )


def ensure_active_framework(framework: Framework, version: FrameworkVersion):
    if not framework.is_active:
        raise HTTPException(
            400,
            "This framework is inactive.",
        )

    if not version.is_active:
        raise HTTPException(
            400,
            "This framework version is inactive.",
        )


def ensure_draft(requirement: FrameworkRequirement):
    if requirement.validation_status != "draft":
        raise HTTPException(
            409,
            "Only draft requirements can be edited. "
            "Approved or rejected requirements cannot be modified.",
        )


def add_requirement_audit(
    db: Session,
    requirement_id: int,
    action: str,
    performed_by: int | None,
    previous_values: dict | None = None,
    new_values: dict | None = None,
    comments: str | None = None,
):
    audit = FrameworkRequirementAudit(
        requirement_id=requirement_id,
        action=action,
        previous_values=previous_values,
        new_values=new_values,
        comments=comments,
        performed_by=performed_by,
    )

    db.add(audit)


# --------------------------------------------------
# CREATE FRAMEWORK REQUIREMENT
# --------------------------------------------------

@router.post(
    "/{framework_id}/versions/{version_id}/requirements/",
    response_model=FrameworkRequirementResponse,
    status_code=201,
)
def create_requirement(
    framework_id: int,
    version_id: int,
    request: FrameworkRequirementCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.manage")
    ),
):
    framework, version = validate_framework_version(
        db,
        framework_id,
        version_id,
        current_user,
    )

    ensure_active_framework(framework, version)

    validate_category(
        db,
        version_id,
        request.category_id,
    )

    requirement = FrameworkRequirement(
        framework_version_id=version_id,
        category_id=request.category_id,
        original_reference=request.original_reference,
        title=request.title,
        statement=request.statement,
        rule_text=request.rule_text,
        operation_text=request.operation_text,
        description=request.description,
        implementation_guidance=request.implementation_guidance,
        source_evidence_excerpt=request.source_evidence_excerpt,
        requirement_type=request.requirement_type,
        criticality=request.criticality,
        applicability=request.applicability,
        source_document_name=request.source_document_name,
        source_page=request.source_page,
        source_clause=request.source_clause,
        source_url=request.source_url,
        extraction_method="manual",
        validation_status="draft",
        created_by=current_user.id,
    )

    try:
        db.add(requirement)
        db.flush()

        add_requirement_audit(
            db=db,
            requirement_id=requirement.id,
            action="created",
            performed_by=current_user.id,
            new_values={
                "title": requirement.title,
                "original_reference": requirement.original_reference,
                "validation_status": "draft",
                "extraction_method": "manual",
            },
        )

        db.commit()
        db.refresh(requirement)

        return requirement

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "Unable to create framework requirement due to a database conflict.",
        )


# --------------------------------------------------
# LIST FRAMEWORK REQUIREMENTS
# --------------------------------------------------

@router.get(
    "/{framework_id}/versions/{version_id}/requirements/",
    response_model=list[FrameworkRequirementResponse],
)
def list_requirements(
    framework_id: int,
    version_id: int,
    validation_status: str | None = None,
    category_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.view")
    ),
):
    validate_framework_version(
        db,
        framework_id,
        version_id,
        current_user,
    )

    query = db.query(FrameworkRequirement).filter(
        FrameworkRequirement.framework_version_id == version_id
    )

    if validation_status:
        allowed_statuses = {"draft", "approved", "rejected"}

        if validation_status not in allowed_statuses:
            raise HTTPException(400, "Invalid validation status.")

        query = query.filter(
            FrameworkRequirement.validation_status == validation_status
        )

    if category_id is not None:
        validate_category(db, version_id, category_id)

        query = query.filter(
            FrameworkRequirement.category_id == category_id
        )

    return query.order_by(
        FrameworkRequirement.id.asc()
    ).all()


# --------------------------------------------------
# GET SINGLE FRAMEWORK REQUIREMENT
# --------------------------------------------------

@router.get(
    "/{framework_id}/versions/{version_id}/requirements/{requirement_id}",
    response_model=FrameworkRequirementResponse,
)
def get_requirement(
    framework_id: int,
    version_id: int,
    requirement_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.view")
    ),
):
    validate_framework_version(
        db,
        framework_id,
        version_id,
        current_user,
    )

    requirement = get_requirement_or_404(db, requirement_id)

    if requirement.framework_version_id != version_id:
        raise HTTPException(
            404,
            "Requirement not found in this framework version.",
        )

    return requirement


# --------------------------------------------------
# UPDATE FRAMEWORK REQUIREMENT
# --------------------------------------------------

@router.put(
    "/{framework_id}/versions/{version_id}/requirements/{requirement_id}",
    response_model=FrameworkRequirementResponse,
)
def update_requirement(
    framework_id: int,
    version_id: int,
    requirement_id: int,
    request: FrameworkRequirementUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.manage")
    ),
):
    framework, version = validate_framework_version(
        db,
        framework_id,
        version_id,
        current_user,
    )

    ensure_active_framework(framework, version)

    requirement = get_requirement_or_404(db, requirement_id)

    if requirement.framework_version_id != version_id:
        raise HTTPException(
            404,
            "Requirement not found in this framework version.",
        )

    ensure_draft(requirement)

    updates = request.model_dump(exclude_unset=True)

    previous_values = {}
    new_values = {}

    if "category_id" in updates:
        validate_category(
            db,
            version_id,
            updates["category_id"],
        )

    for field, value in updates.items():

        if field in {"title", "statement"} and value is not None:
            value = value.strip()

            if not value:
                raise HTTPException(
                    422,
                    f"{field} cannot be empty.",
                )

        if field == "requirement_type" and value is not None:
            value = value.strip().lower()

        previous_values[field] = getattr(requirement, field)
        new_values[field] = value

        setattr(requirement, field, value)

    try:
        add_requirement_audit(
            db=db,
            requirement_id=requirement.id,
            action="updated",
            performed_by=current_user.id,
            previous_values=previous_values,
            new_values=new_values,
        )

        db.commit()
        db.refresh(requirement)

        return requirement

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409,
            "Unable to update requirement due to a database conflict.",
        )


# --------------------------------------------------
# APPROVE OR REJECT FRAMEWORK REQUIREMENT
# --------------------------------------------------

@router.patch(
    "/{framework_id}/versions/{version_id}/requirements/{requirement_id}/validation",
    response_model=FrameworkRequirementResponse,
)
def validate_requirement(
    framework_id: int,
    version_id: int,
    requirement_id: int,
    request: FrameworkRequirementValidation,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.manage")
    ),
):
    framework, version = validate_framework_version(
        db,
        framework_id,
        version_id,
        current_user,
    )

    ensure_active_framework(framework, version)

    requirement = get_requirement_or_404(db, requirement_id)

    if requirement.framework_version_id != version_id:
        raise HTTPException(
            404,
            "Requirement not found in this framework version.",
        )

    ensure_draft(requirement)

    previous_status = requirement.validation_status
    now = datetime.now(timezone.utc)

    requirement.validation_status = request.validation_status
    requirement.validated_by = current_user.id
    requirement.validated_at = now

    add_requirement_audit(
        db=db,
        requirement_id=requirement.id,
        action=request.validation_status,
        performed_by=current_user.id,
        previous_values={
            "validation_status": previous_status,
        },
        new_values={
            "validation_status": request.validation_status,
            "validated_by": current_user.id,
            "validated_at": now.isoformat(),
        },
        comments=request.comments,
    )

    db.commit()
    db.refresh(requirement)

    return requirement


# --------------------------------------------------
# ACTIVATE OR DEACTIVATE REQUIREMENT
# --------------------------------------------------

@router.patch(
    "/{framework_id}/versions/{version_id}/requirements/{requirement_id}/status",
    response_model=FrameworkRequirementResponse,
)
def update_requirement_status(
    framework_id: int,
    version_id: int,
    requirement_id: int,
    request: FrameworkRequirementStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.manage")
    ),
):
    framework, version = validate_framework_version(
        db,
        framework_id,
        version_id,
        current_user,
    )

    ensure_active_framework(framework, version)

    requirement = get_requirement_or_404(db, requirement_id)

    if requirement.framework_version_id != version_id:
        raise HTTPException(
            404,
            "Requirement not found in this framework version.",
        )

    if requirement.validation_status != "approved":
        raise HTTPException(
            409,
            "Only approved requirements can be activated or deactivated.",
        )

    previous_status = requirement.is_active
    requirement.is_active = request.is_active

    action = "activated" if request.is_active else "deactivated"

    add_requirement_audit(
        db=db,
        requirement_id=requirement.id,
        action=action,
        performed_by=current_user.id,
        previous_values={
            "is_active": previous_status,
        },
        new_values={
            "is_active": request.is_active,
        },
    )

    db.commit()
    db.refresh(requirement)

    return requirement


# --------------------------------------------------
# FRAMEWORK REQUIREMENT AUDIT HISTORY
# --------------------------------------------------

@router.get(
    "/{framework_id}/versions/{version_id}/requirements/{requirement_id}/audit-history",
    response_model=list[dict],
)
def get_requirement_audit_history(
    framework_id: int,
    version_id: int,
    requirement_id: int,
    action: str | None = None,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.view")
    ),
):
    validate_framework_version(
        db,
        framework_id,
        version_id,
        current_user,
    )

    requirement = get_requirement_or_404(db, requirement_id)

    if requirement.framework_version_id != version_id:
        raise HTTPException(
            404,
            "Requirement not found in this framework version.",
        )

    allowed_actions = {
        "created",
        "updated",
        "approved",
        "rejected",
        "activated",
        "deactivated",
    }

    if action and action not in allowed_actions:
        raise HTTPException(400, "Invalid audit action filter.")

    if start_date and end_date and start_date > end_date:
        raise HTTPException(
            400,
            "Start date cannot be later than end date.",
        )

    query = (
        db.query(FrameworkRequirementAudit, User)
        .outerjoin(
            User,
            FrameworkRequirementAudit.performed_by == User.id,
        )
        .filter(
            FrameworkRequirementAudit.requirement_id == requirement_id
        )
    )

    if action:
        query = query.filter(
            FrameworkRequirementAudit.action == action
        )

    if start_date:
        query = query.filter(
            FrameworkRequirementAudit.performed_at >= start_date
        )

    if end_date:
        query = query.filter(
            FrameworkRequirementAudit.performed_at <= end_date
        )

    audit_records = query.order_by(
        FrameworkRequirementAudit.performed_at.desc(),
        FrameworkRequirementAudit.id.desc(),
    ).all()

    descriptions = {
        "created": "Requirement created",
        "updated": "Requirement updated",
        "approved": "Requirement approved",
        "rejected": "Requirement rejected",
        "activated": "Requirement activated",
        "deactivated": "Requirement deactivated",
    }

    return [
        {
            "id": record.id,
            "requirement_id": record.requirement_id,
            "action": record.action,
            "action_description": descriptions.get(
                record.action,
                record.action.replace("_", " ").title(),
            ),
            "previous_values": record.previous_values,
            "new_values": record.new_values,
            "comments": record.comments,
            "performed_by": record.performed_by,
            "performed_by_name": user.full_name if user else None,
            "performed_by_email": user.email if user else None,
            "performed_at": record.performed_at,
        }
        for record, user in audit_records
    ]
