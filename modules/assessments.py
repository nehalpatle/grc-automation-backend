from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import or_, func
from sqlalchemy.exc import IntegrityError

from database import get_db
from modules.auth import get_current_user
from models import (
    User, Organization, Assessment, FrameworkVersion, Subsidiary,
    AssessmentWorkflow, RegionalControlSet, RegionalControlSetVersion,
    RegionalControl, RegionalMandatoryControl, FrameworkRequirement
)
from models.organization_region import OrganizationRegion
from schemas.assessment import AssessmentCreate, AssessmentUpdate, AssessmentResponse, AssessmentStatusUpdate
from services.organization_access_service import (
    get_user_role_names, is_platform_admin, require_organization_access,
)

router = APIRouter(prefix="/api/v1/assessments", tags=["Assessment Management"])
VALID_STATUSES = {"draft", "in_progress", "submitted", "under_review", "completed", "cancelled"}


def _assessment_query(db: Session, user: User):
    """Return assessments visible through any of the user's active roles.

    Users may hold multiple roles (for example, GRC Analyst + Reviewer).
    Do not let the reviewer branch hide assessments that are visible through
    the user's organization/analyst assignment.
    """
    q = db.query(Assessment)
    roles = get_user_role_names(user)
    if is_platform_admin(user):
        return q

    visibility_conditions = []

    # Reviewer access is assessment-specific.
    if "reviewer" in roles:
        visibility_conditions.append(Assessment.assigned_reviewer_id == user.id)

    # Organization roles are scoped to active organization assignments.
    if roles.intersection({"grc_manager", "grc_analyst", "viewer"}):
        from models import OrganizationUserAssignment
        org_ids = db.query(OrganizationUserAssignment.organization_id).filter(
            OrganizationUserAssignment.user_id == user.id,
            OrganizationUserAssignment.is_active.is_(True),
        )
        organization_scope = Assessment.organization_id.in_(org_ids)

        if "grc_analyst" in roles and "grc_manager" not in roles:
            organization_scope = organization_scope & or_(
                Assessment.assigned_analyst_id == user.id,
                Assessment.assigned_analyst_id.is_(None),
            )
        visibility_conditions.append(organization_scope)

    if visibility_conditions:
        return q.filter(or_(*visibility_conditions))
    return q.filter(Assessment.id == -1)

def _get_accessible(db, user, assessment_id):
    item = _assessment_query(db, user).filter(Assessment.id == assessment_id).first()
    if not item:
        raise HTTPException(404, "Assessment not found or you do not have access.")
    return item


def _next_code(db, organization_id):
    count = db.query(func.count(Assessment.id)).filter(Assessment.organization_id == organization_id).scalar() or 0
    return f"ASM-{organization_id:04d}-{count + 1:05d}"


@router.get("", response_model=list[AssessmentResponse])
def list_assessments(
    organization_id: int | None = None,
    status_filter: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    q = _assessment_query(db, current_user)
    if organization_id:
        q = q.filter(Assessment.organization_id == organization_id)
    if status_filter:
        q = q.filter(Assessment.status == status_filter)
    return q.order_by(Assessment.updated_at.desc(), Assessment.id.desc()).all()


@router.post("", response_model=AssessmentResponse, status_code=status.HTTP_201_CREATED)
def create_assessment(
    request: AssessmentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    roles = get_user_role_names(current_user)
    if not is_platform_admin(current_user) and not roles.intersection({"grc_manager", "grc_analyst"}):
        raise HTTPException(403, "Only a GRC Manager, GRC Analyst or Platform Admin can create assessments.")
    require_organization_access(db, current_user, request.organization_id)
    org = db.query(Organization).filter(Organization.id == request.organization_id, Organization.is_active.is_(True)).first()
    version = db.query(FrameworkVersion).filter(FrameworkVersion.id == request.framework_version_id, FrameworkVersion.is_active.is_(True)).first()
    if not org or not version:
        raise HTTPException(400, "Select an active organization and framework version.")
    subsidiary = None
    if request.subsidiary_id:
        subsidiary = db.query(Subsidiary).filter(Subsidiary.id == request.subsidiary_id, Subsidiary.organization_id == request.organization_id).first()
        if not subsidiary:
            raise HTTPException(400, "The selected subsidiary does not belong to this organization.")
    if subsidiary and not subsidiary.region_id:
        raise HTTPException(400, "The selected subsidiary is not assigned to a region.")
    # A subsidiary's region is authoritative; do not let the assessment form
    # select a different region or a different regional Control Set.
    region_id = subsidiary.region_id if subsidiary else request.region_id
    if region_id:
        region = db.query(OrganizationRegion).filter(OrganizationRegion.id == region_id, OrganizationRegion.organization_id == request.organization_id).first()
        if not region:
            raise HTTPException(400, "The selected region does not belong to this organization.")
    regional_version = None
    initial_controls = []
    if region_id is not None:
        regional_set = db.query(RegionalControlSet).filter(
            RegionalControlSet.organization_id == request.organization_id,
            RegionalControlSet.region_id == region_id,
            RegionalControlSet.subsidiary_id.is_(None),
            RegionalControlSet.is_active.is_(True),
            RegionalControlSet.status == "finalized",
        ).first()
        if not regional_set:
            raise HTTPException(
                409,
                "No finalized regional Control Set exists for this subsidiary's region. Finalize the region's common Control Set before creating an assessment.",
            )
        regional_version = db.query(RegionalControlSetVersion).filter(
            RegionalControlSetVersion.regional_control_set_id == regional_set.id,
            RegionalControlSetVersion.version_number == regional_set.current_version_number,
            RegionalControlSetVersion.status == "finalized",
        ).first()
        if not regional_version:
            raise HTTPException(409, "The region's active Control Set version is not finalized.")
        framework_controls = db.query(RegionalControl).filter(
            RegionalControl.regional_control_set_version_id == regional_version.id,
            RegionalControl.is_active.is_(True),
        ).all()
        mandatory_controls = db.query(RegionalMandatoryControl).filter(
            RegionalMandatoryControl.regional_control_set_version_id == regional_version.id,
            RegionalMandatoryControl.is_active.is_(True),
        ).all()
        framework_requirement_ids = [c.framework_requirement_id for c in framework_controls if c.framework_requirement_id]
        requirement_rows = db.query(FrameworkRequirement).filter(FrameworkRequirement.id.in_(framework_requirement_ids)).all() if framework_requirement_ids else []
        requirement_by_id = {item.id: item for item in requirement_rows}
        initial_controls = [
            {
                "control": c.control_code or f"REQ-{c.framework_requirement_id or c.id}",
                "title": c.control_title,
                "requirement": (requirement_by_id.get(c.framework_requirement_id).statement if requirement_by_id.get(c.framework_requirement_id) else None) or c.control_description or "",
                "rule": (requirement_by_id.get(c.framework_requirement_id).rule_text if requirement_by_id.get(c.framework_requirement_id) else None) or c.control_description or "",
                "operation": ((requirement_by_id.get(c.framework_requirement_id).operation_text or requirement_by_id.get(c.framework_requirement_id).implementation_guidance) if requirement_by_id.get(c.framework_requirement_id) else None) or "",
                "criticality": c.priority or "medium",
                "framework_requirement_id": c.framework_requirement_id,
                "regional_control_id": c.id,
                "source": c.selection_source or "Framework",
            }
            for c in framework_controls
        ] + [
            {
                "control": c.control_code,
                "title": c.title,
                "requirement": c.description or "",
                "rule": c.description or "",
                "operation": "",
                "criticality": c.priority or "high",
                "regional_control_id": c.id,
                "source": "Regional mandatory",
            }
            for c in mandatory_controls
        ]

    item = Assessment(
        organization_id=request.organization_id,
        assessment_code=_next_code(db, request.organization_id),
        assessment_name=request.assessment_name.strip(),
        description=request.description,
        subsidiary_id=request.subsidiary_id,
        region_id=region_id,
        framework_version_id=request.framework_version_id,
        period_start_date=request.period_start_date,
        period_end_date=request.period_end_date,
        due_date=request.due_date,
        status="draft",
        assigned_analyst_id=request.assigned_analyst_id or current_user.id,
        assigned_reviewer_id=request.assigned_reviewer_id,
        created_by=current_user.id,
    )
    try:
        db.add(item)
        db.flush()
        if regional_version is not None:
            db.add(AssessmentWorkflow(
                assessment_id=item.id,
                scope_version=1,
                controls=initial_controls,
                control_changes=[],
                evidence_records=[],
                evaluation_runs=[],
                improvement_plans=[],
            ))
        db.commit()
        db.refresh(item)
        return item
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Assessment code conflict. Please retry.")


@router.get("/{assessment_id}", response_model=AssessmentResponse)
def get_assessment(assessment_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _get_accessible(db, current_user, assessment_id)


@router.patch("/{assessment_id}", response_model=AssessmentResponse)
def update_assessment(assessment_id: int, request: AssessmentUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    item = _get_accessible(db, current_user, assessment_id)
    roles = get_user_role_names(current_user)
    if not is_platform_admin(current_user) and not roles.intersection({"grc_manager", "grc_analyst"}):
        raise HTTPException(403, "You cannot update this assessment.")
    changes = request.model_dump(exclude_unset=True)

    # Framework selection is sourced from Framework Modules. Validate the selected
    # version before changing the assessment's framework scope.
    if "framework_version_id" in changes and changes["framework_version_id"] is not None:
        version = db.query(FrameworkVersion).filter(
            FrameworkVersion.id == changes["framework_version_id"],
            FrameworkVersion.is_active.is_(True),
        ).first()
        if not version:
            raise HTTPException(400, "Select an active framework version from Framework Modules.")

    next_subsidiary_id = changes.get("subsidiary_id", item.subsidiary_id)
    if next_subsidiary_id:
        subsidiary = db.query(Subsidiary).filter(
            Subsidiary.id == next_subsidiary_id,
            Subsidiary.organization_id == item.organization_id,
        ).first()
        if not subsidiary:
            raise HTTPException(400, "The selected subsidiary does not belong to this organization.")
        # A subsidiary's region is authoritative for subsidiary assessments.
        if "region_id" not in changes or changes.get("region_id") is None:
            changes["region_id"] = subsidiary.region_id

    if changes.get("region_id"):
        region = db.query(OrganizationRegion).filter(
            OrganizationRegion.id == changes["region_id"],
            OrganizationRegion.organization_id == item.organization_id,
        ).first()
        if not region:
            raise HTTPException(400, "The selected region does not belong to this organization.")

    for field, value in changes.items():
        setattr(item, field, value.strip() if field == "assessment_name" and isinstance(value, str) else value)
    item.updated_at = datetime.now(timezone.utc)
    db.commit(); db.refresh(item)
    return item


@router.patch("/{assessment_id}/status", response_model=AssessmentResponse)
def update_assessment_status(assessment_id: int, request: AssessmentStatusUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    item = _get_accessible(db, current_user, assessment_id)
    next_status = request.status.strip().lower()
    if next_status not in VALID_STATUSES:
        raise HTTPException(422, f"Status must be one of: {', '.join(sorted(VALID_STATUSES))}.")
    roles = get_user_role_names(current_user)
    if not is_platform_admin(current_user) and not roles.intersection({"grc_manager", "grc_analyst", "reviewer"}):
        raise HTTPException(403, "You cannot change this assessment status.")
    item.status = next_status
    now = datetime.now(timezone.utc)
    if next_status == "submitted" and item.submitted_at is None:
        item.submitted_at = now
    if next_status == "completed":
        item.completed_at = now
    item.updated_at = now
    db.commit(); db.refresh(item)
    return item
