import json
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from io import BytesIO
from difflib import SequenceMatcher
from openpyxl import load_workbook

from database import get_db
from modules.auth import get_current_user
from models import (
    User,
    Organization,
    OrganizationRegion,
    Subsidiary,
    Framework,
    FrameworkVersion,
    FrameworkRequirement,
    RegionalControlSet,
    RegionalControlSetVersion,
    RegionalControl,
    RegionalMandatoryControl,
    ControlRecommendation,
)
from services.permission_service import require_permission, require_any_permission
from services.organization_access_service import require_organization_access
from gemini_service import generate_ai_response, get_ai_config


router = APIRouter(
    prefix="/api/v1/regional-control-sets",
    tags=["Regional Control Sets"],
)


class ControlSetCreate(BaseModel):
    organization_id: int
    region_id: int
    name: str = Field(min_length=2, max_length=200)
    description: str | None = None


class ControlSetUpdate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    description: str | None = None


class FrameworkControlCreate(BaseModel):
    framework_requirement_id: int
    priority: str = "medium"
    applicability_justification: str | None = None
    is_mandatory: bool = False


class MandatoryControlCreate(BaseModel):
    control_code: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=500)
    description: str = Field(min_length=1)
    regulatory_source: str | None = None
    source_reference: str | None = None
    applicability_justification: str = Field(min_length=1)
    priority: str = "high"


class RecommendationReview(BaseModel):
    decision: str
    analyst_comments: str | None = None
    regional_control_set_version_id: int | None = None

def require_view():
    return require_permission("frameworks.view")


def require_manage():
    return require_permission("controls.manage")


def get_set(db: Session, set_id: int):
    item = db.query(RegionalControlSet).filter(
        RegionalControlSet.id == set_id,
        RegionalControlSet.is_active.is_(True),
    ).first()
    if not item:
        raise HTTPException(404, "Regional control set not found.")
    return item


def get_version(db: Session, version_id: int):
    item = db.query(RegionalControlSetVersion).filter(
        RegionalControlSetVersion.id == version_id
    ).first()
    if not item:
        raise HTTPException(404, "Control set version not found.")
    return item


def check_org_access(db, user, organization_id):
    require_organization_access(db, user, organization_id)


def check_version_access(db, user, version_id):
    version = get_version(db, version_id)
    control_set = get_set(db, version.regional_control_set_id)
    check_org_access(db, user, control_set.organization_id)
    return control_set, version


def check_draft(version):
    if version.status != "draft":
        raise HTTPException(
            409,
            "This version is not a draft. Create a new version before editing.",
        )


def requirement_for_org(db, requirement_id, organization_id):
    # Fetch by primary key first, then normalize legacy/imported values in
    # Python. This avoids SQL collation/NULL differences between databases
    # (SQLite locally vs PostgreSQL in deployment) from rejecting a control
    # that the framework picker has already identified as approved.
    requirement = db.query(FrameworkRequirement).filter(
        FrameworkRequirement.id == requirement_id
    ).first()

    if not requirement:
        raise HTTPException(404, "The selected framework requirement no longer exists. Refresh the framework controls.")

    validation_status = str(requirement.validation_status or "approved").strip().casefold()
    is_active = requirement.is_active is not False and requirement.is_active != 0

    # Match the existing assessment Control Selection page: an active
    # requirement is selectable unless it has explicitly been rejected.
    # Draft/imported requirements are part of the framework catalogue and
    # were previously visible in that picker; requiring "approved" here
    # made the regional picker show zero controls for those frameworks.
    if not is_active or validation_status == "rejected":
        raise HTTPException(
            409,
            f"Framework requirement {requirement_id} is not selectable (status={validation_status or 'unset'}, active={is_active}). Only active, non-rejected requirements can be added.",
        )

    framework_version = db.query(FrameworkVersion).filter(
        FrameworkVersion.id == requirement.framework_version_id,
        FrameworkVersion.is_active.is_(True),
    ).first()

    if not framework_version:
        raise HTTPException(400, "The framework version is inactive or unavailable.")

    framework = db.query(Framework).filter(
        Framework.id == framework_version.framework_id,
        Framework.is_active.is_(True),
    ).first()

    if not framework:
        raise HTTPException(400, "The framework is inactive or unavailable.")

    if framework.organization_id not in (None, organization_id):
        raise HTTPException(
            403,
            "This framework does not belong to this organization.",
        )

    return requirement


def version_response(db, version):
    controls = db.query(RegionalControl).filter(
        RegionalControl.regional_control_set_version_id == version.id,
        RegionalControl.is_active.is_(True),
    ).order_by(RegionalControl.display_order, RegionalControl.id).all()

    mandatory = db.query(RegionalMandatoryControl).filter(
        RegionalMandatoryControl.regional_control_set_version_id == version.id,
        RegionalMandatoryControl.is_active.is_(True),
    ).order_by(RegionalMandatoryControl.id).all()

    requirement_ids = [c.framework_requirement_id for c in controls if c.framework_requirement_id]
    requirements = {}
    if requirement_ids:
        requirements = {
            item.id: item
            for item in db.query(FrameworkRequirement).filter(
                FrameworkRequirement.id.in_(requirement_ids)
            ).all()
        }

    return {
        "id": version.id,
        "regional_control_set_id": version.regional_control_set_id,
        "version_number": version.version_number,
        "version_name": version.version_name,
        "description": version.description,
        "configuration_method": version.configuration_method,
        "status": version.status,
        "source_file_name": version.source_file_name,
        "created_at": version.created_at,
        "finalized_at": version.finalized_at,
        "framework_controls": [
            {
                "id": c.id,
                "framework_requirement_id": c.framework_requirement_id,
                "control_code": c.control_code,
                "category_name": c.category_name,
                "control_title": c.control_title,
                "control_description": c.control_description,
                "applicability_justification": c.applicability_justification,
                "priority": c.priority,
                "is_mandatory": c.is_mandatory,
                "selection_source": c.selection_source,
                "rule_text": getattr(requirements.get(c.framework_requirement_id), "rule_text", None),
                "operation_text": getattr(requirements.get(c.framework_requirement_id), "operation_text", None),
                "implementation_guidance": getattr(requirements.get(c.framework_requirement_id), "implementation_guidance", None),
                "source_evidence_excerpt": getattr(requirements.get(c.framework_requirement_id), "source_evidence_excerpt", None),
                "custom_attributes": getattr(requirements.get(c.framework_requirement_id), "custom_attributes", {}) or {},
            }
            for c in controls
        ],
        "mandatory_controls": [
            {
                "id": c.id,
                "control_code": c.control_code,
                "title": c.title,
                "description": c.description,
                "regulatory_source": c.regulatory_source,
                "source_reference": c.source_reference,
                "applicability_justification": c.applicability_justification,
                "priority": c.priority,
            }
            for c in mandatory
        ],
    }


@router.post("/", status_code=201)
def create_control_set(
    payload: ControlSetCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    check_org_access(db, current_user, payload.organization_id)

    region = db.query(OrganizationRegion).filter(
        OrganizationRegion.id == payload.region_id,
        OrganizationRegion.organization_id == payload.organization_id,
        OrganizationRegion.is_active.is_(True),
    ).first()

    if not region:
        raise HTTPException(404, "Active region not found for this organization.")

    # Regional Control Sets are shared by every subsidiary in the region.
    # This endpoint intentionally creates only region-level sets; there is no
    # subsidiary_id in ControlSetCreate and no subsidiary-specific branch.
    existing = db.query(RegionalControlSet).filter(
        RegionalControlSet.organization_id == payload.organization_id,
        RegionalControlSet.region_id == payload.region_id,
        RegionalControlSet.subsidiary_id.is_(None),
    ).first()

    if existing:
        raise HTTPException(409, "A control set already exists for this organization and region.")

    code = f"RCS-{payload.organization_id}-{payload.region_id}"
    control_set = RegionalControlSet(
        organization_id=payload.organization_id,
        region_id=payload.region_id,
        subsidiary_id=None,
        control_set_code=code,
        name=payload.name,
        description=payload.description,
        status="draft",
        current_version_number=1,
        created_by=current_user.id,
    )
    db.add(control_set)
    db.flush()

    version = RegionalControlSetVersion(
        regional_control_set_id=control_set.id,
        version_number=1,
        version_name="Version 1",
        description="Initial regional control set configuration",
        configuration_method="manual",
        status="draft",
        created_by=current_user.id,
    )
    db.add(version)
    db.commit()
    db.refresh(control_set)
    db.refresh(version)

    return {
        "message": "Regional control set created.",
        "control_set_id": control_set.id,
        "version_id": version.id,
        "control_set_code": control_set.control_set_code,
        "status": control_set.status,
    }


@router.put("/{set_id}")
def update_control_set(
    set_id: int,
    payload: ControlSetUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    item = get_set(db, set_id)
    check_org_access(db, current_user, item.organization_id)
    item.name = payload.name.strip()
    item.description = payload.description.strip() if payload.description else None
    db.commit()
    db.refresh(item)
    return {"message": "Regional Control Set details updated.", "id": item.id, "name": item.name, "description": item.description}


@router.get("/organization/{organization_id}")
def list_control_sets(
    organization_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_view()),
):
    check_org_access(db, current_user, organization_id)

    sets = db.query(RegionalControlSet).filter(
        RegionalControlSet.organization_id == organization_id,
        RegionalControlSet.is_active.is_(True),
    ).order_by(RegionalControlSet.id).all()

    result = []
    for item in sets:
        version = db.query(RegionalControlSetVersion).filter(
            RegionalControlSetVersion.regional_control_set_id == item.id,
            RegionalControlSetVersion.version_number == item.current_version_number,
        ).first()

        region = db.query(OrganizationRegion).filter(
            OrganizationRegion.id == item.region_id
        ).first()

        result.append({
            "id": item.id,
            "control_set_code": item.control_set_code,
            "name": item.name,
            "description": item.description,
            "region_id": item.region_id,
            "subsidiary_id": item.subsidiary_id,
            "region_name": region.region_name if region else None,
            "status": item.status,
            "current_version_number": item.current_version_number,
            "current_version_id": version.id if version else None,
        })

    return result


@router.get("/{set_id}")
def get_control_set_details(
    set_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_view()),
):
    item = get_set(db, set_id)
    check_org_access(db, current_user, item.organization_id)

    versions = db.query(RegionalControlSetVersion).filter(
        RegionalControlSetVersion.regional_control_set_id == item.id
    ).order_by(RegionalControlSetVersion.version_number.desc()).all()

    return {
        "id": item.id,
        "organization_id": item.organization_id,
        "region_id": item.region_id,
        "subsidiary_id": item.subsidiary_id,
        "control_set_code": item.control_set_code,
        "name": item.name,
        "description": item.description,
        "status": item.status,
        "current_version_number": item.current_version_number,
        "versions": [version_response(db, v) for v in versions],
    }


@router.post("/{set_id}/versions", status_code=201)
def create_draft_version(
    set_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    item = get_set(db, set_id)
    check_org_access(db, current_user, item.organization_id)

    latest = db.query(RegionalControlSetVersion).filter(
        RegionalControlSetVersion.regional_control_set_id == item.id
    ).order_by(RegionalControlSetVersion.version_number.desc()).first()

    if latest and latest.status == "draft":
        raise HTTPException(409, "A draft version already exists.")

    number = (latest.version_number if latest else 0) + 1
    version = RegionalControlSetVersion(
        regional_control_set_id=item.id,
        version_number=number,
        version_name=f"Version {number}",
        description="New editable regional draft version",
        configuration_method="manual",
        status="draft",
        created_by=current_user.id,
    )
    db.add(version)
    db.flush()

    # Start from the current finalized set so editing means modifying the
    # existing regional baseline, not accidentally creating an empty set.
    if latest:
        existing_controls = db.query(RegionalControl).filter(
            RegionalControl.regional_control_set_version_id == latest.id,
            RegionalControl.is_active.is_(True),
        ).all()
        for source in existing_controls:
            db.add(RegionalControl(
                regional_control_set_version_id=version.id,
                framework_requirement_id=source.framework_requirement_id,
                source_recommendation_id=None,
                control_code=source.control_code,
                category_name=source.category_name,
                control_title=source.control_title,
                control_description=source.control_description,
                applicability_justification=source.applicability_justification,
                priority=source.priority,
                is_mandatory=source.is_mandatory,
                selection_source=source.selection_source,
                display_order=source.display_order,
                is_active=True,
                created_by=current_user.id,
            ))
        existing_mandatory = db.query(RegionalMandatoryControl).filter(
            RegionalMandatoryControl.regional_control_set_version_id == latest.id,
            RegionalMandatoryControl.is_active.is_(True),
        ).all()
        for source in existing_mandatory:
            db.add(RegionalMandatoryControl(
                regional_control_set_version_id=version.id,
                control_code=source.control_code,
                title=source.title,
                description=source.description,
                regulatory_source=source.regulatory_source,
                source_reference=source.source_reference,
                applicability_justification=source.applicability_justification,
                priority=source.priority,
                is_active=True,
                created_by=current_user.id,
            ))

    item.current_version_number = number
    item.status = "draft"
    item.finalized_by = None
    item.finalized_at = None
    db.commit()
    db.refresh(version)

    return {"message": "Draft version created.", "version_id": version.id, "version_number": number}


@router.post("/versions/{version_id}/framework-controls", status_code=201)
def add_framework_control(
    version_id: int,
    payload: FrameworkControlCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    control_set, version = check_version_access(db, current_user, version_id)
    check_draft(version)

    requirement = requirement_for_org(
        db, payload.framework_requirement_id, control_set.organization_id
    )

    exists = db.query(RegionalControl).filter(
        RegionalControl.regional_control_set_version_id == version.id,
        RegionalControl.framework_requirement_id == requirement.id,
    ).first()

    if exists:
        raise HTTPException(409, "This framework requirement is already selected.")

    control = RegionalControl(
        regional_control_set_version_id=version.id,
        framework_requirement_id=requirement.id,
        control_code=requirement.original_reference or f"REQ-{requirement.id}",
        category_name=None,
        control_title=requirement.title,
        control_description=requirement.statement or requirement.description,
        applicability_justification=payload.applicability_justification,
        priority=payload.priority,
        is_mandatory=payload.is_mandatory,
        selection_source="manual",
        display_order=0,
        is_active=True,
        created_by=current_user.id,
    )
    db.add(control)
    db.commit()
    db.refresh(control)

    return {"message": "Framework control added.", "control_id": control.id}


@router.delete("/versions/{version_id}/framework-controls/{control_id}")
def remove_framework_control(
    version_id: int,
    control_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    _, version = check_version_access(db, current_user, version_id)
    check_draft(version)

    control = db.query(RegionalControl).filter(
        RegionalControl.id == control_id,
        RegionalControl.regional_control_set_version_id == version.id,
    ).first()

    if not control:
        raise HTTPException(404, "Framework control not found.")

    control.is_active = False
    db.commit()
    return {"message": "Framework control removed from the draft."}


@router.post("/versions/{version_id}/mandatory-controls", status_code=201)
def add_mandatory_control(
    version_id: int,
    payload: MandatoryControlCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    _, version = check_version_access(db, current_user, version_id)
    check_draft(version)

    duplicate = db.query(RegionalMandatoryControl).filter(
        RegionalMandatoryControl.regional_control_set_version_id == version.id,
        RegionalMandatoryControl.control_code == payload.control_code,
    ).first()

    if duplicate:
        raise HTTPException(409, "This mandatory control code already exists.")

    control = RegionalMandatoryControl(
        regional_control_set_version_id=version.id,
        control_code=payload.control_code,
        title=payload.title,
        description=payload.description,
        regulatory_source=payload.regulatory_source,
        source_reference=payload.source_reference,
        applicability_justification=payload.applicability_justification,
        priority=payload.priority,
        is_active=True,
        created_by=current_user.id,
    )
    db.add(control)
    db.commit()
    db.refresh(control)

    return {"message": "Regional mandatory control added.", "control_id": control.id}


@router.post("/versions/{version_id}/finalize")
def finalize_control_set(
    version_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    item, version = check_version_access(db, current_user, version_id)
    check_draft(version)

    framework_count = db.query(RegionalControl).filter(
        RegionalControl.regional_control_set_version_id == version.id,
        RegionalControl.is_active.is_(True),
    ).count()

    mandatory_count = db.query(RegionalMandatoryControl).filter(
        RegionalMandatoryControl.regional_control_set_version_id == version.id,
        RegionalMandatoryControl.is_active.is_(True),
    ).count()

    if framework_count + mandatory_count == 0:
        raise HTTPException(400, "Add at least one control before finalizing.")

    now = datetime.now(timezone.utc)
    version.status = "finalized"
    version.finalized_by = current_user.id
    version.finalized_at = now
    item.status = "finalized"
    item.finalized_by = current_user.id
    item.finalized_at = now
    db.commit()

    return {"message": "Control set version finalized.", "version_number": version.version_number}


def _parse_ai_recommendations(raw_response: str) -> list[dict]:
    """Parse provider JSON robustly; accept an array or an object wrapper."""
    if not raw_response or not raw_response.strip():
        raise ValueError("The AI provider returned an empty response.")

    cleaned = raw_response.strip()
    cleaned = re.sub(r"^\s*```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```\s*$", "", cleaned)

    parsed = None
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        # Optional repair library: use it when installed, but do not make it
        # a hard runtime dependency for the regional recommendation feature.
        try:
            from json_repair import repair_json
            repaired = repair_json(cleaned, return_objects=True)
            parsed = repaired
        except ImportError:
            raise ValueError(
                "The AI provider returned invalid JSON. Install json-repair or retry the request."
            )
        except Exception as repair_error:
            raise ValueError(
                f"The AI provider returned malformed JSON ({type(repair_error).__name__})."
            ) from repair_error

    if isinstance(parsed, dict):
        parsed = parsed.get("recommendations", parsed.get("controls", []))

    if not isinstance(parsed, list):
        raise ValueError("The AI response must contain a recommendations array.")

    valid = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("control_title") or "").strip()
        if not title:
            continue
        valid.append({
            "title": title,
            "description": str(item.get("description") or item.get("control_description") or "").strip(),
            "applicability_justification": str(item.get("applicability_justification") or item.get("rationale") or "").strip(),
            "priority": str(item.get("priority") or "medium").strip().lower(),
            "regulatory_reference": str(item.get("regulatory_reference") or "").strip(),
            "source_url": str(item.get("source_url") or "").strip(),
            "source_publication": str(item.get("source_publication") or "").strip(),
        })

    if not valid:
        raise ValueError("The AI response did not contain any usable control recommendations.")
    return valid


@router.post("/organization/{organization_id}/region/{region_id}/ai-recommendations")
async def generate_recommendations(
    organization_id: int,
    region_id: int,
    domain: str | None = None,
    # Kept only for compatibility with older frontend builds. Region/domain
    # recommendations are organization- and region-scoped, not subsidiary-scoped.
    subsidiary_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_any_permission("controls.manage", "frameworks.manage")),
):
    check_org_access(db, current_user, organization_id)

    region = db.query(OrganizationRegion).filter(
        OrganizationRegion.id == region_id,
        OrganizationRegion.organization_id == organization_id,
        OrganizationRegion.is_active.is_(True),
    ).first()
    if not region:
        raise HTTPException(404, "Active organization region not found.")

    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()
    if not organization:
        raise HTTPException(404, "Organization not found.")

    selected_domain = (domain or organization.industry or "").strip()[:150]
    if not selected_domain:
        raise HTTPException(
            422,
            "Select a business domain or configure the organization's industry before requesting AI suggestions.",
        )

    requirements = (
        db.query(FrameworkRequirement, Framework, FrameworkVersion)
        .join(FrameworkVersion, FrameworkVersion.id == FrameworkRequirement.framework_version_id)
        .join(Framework, Framework.id == FrameworkVersion.framework_id)
        .filter(
            FrameworkRequirement.is_active.is_(True),
            FrameworkRequirement.validation_status == "approved",
            FrameworkVersion.is_active.is_(True),
            Framework.is_active.is_(True),
            (Framework.organization_id.is_(None) | (Framework.organization_id == organization_id)),
        )
        .limit(100)
        .all()
    )

    requirement_data = [
        {
            "requirement_id": req.id,
            "framework": framework.name,
            "framework_version": framework_version.version_code,
            "reference": req.original_reference,
            "title": req.title,
            "statement": req.statement,
            "criticality": req.criticality,
        }
        for req, framework, framework_version in requirements
    ]

    # Avoid JSON object literals inside an f-string. The provider is explicitly
    # asked for a JSON object because Groq JSON mode requires an object root.
    prompt = f"""
You are an experienced GRC control applicability analyst.

Organization: {organization.name}
Business domain: {selected_domain}
Operating region: {region.region_name} ({region.region_code})

Generate 10 to 20 practical, domain-specific and region-specific controls.
Consider regulatory, operational, people, technology, supplier, physical
security, privacy, resilience and environmental controls where relevant.
Use the approved framework requirements below as context, not as a prerequisite.
Do not claim that a control is legally mandatory unless the supplied context
supports that claim. Never invent laws, citations, URLs, publications, or IDs.

Return a single valid JSON object with one property named recommendations.
That property must be an array of objects. Each object must have these string
properties: title, description, applicability_justification, priority,
regulatory_reference, source_url, source_publication.
Priority must be one of critical, high, medium, low. Use empty strings when
reliable source details are unavailable. Return JSON only, without Markdown.

Approved framework requirements:
{json.dumps(requirement_data, ensure_ascii=False)}
"""

    try:
        provider, _, model = get_ai_config(organization_id)
        raw = await generate_ai_response(
            prompt,
            organization_id=organization_id,
            json_mode=True,
        )
        recommendations = _parse_ai_recommendations(raw)
    except HTTPException:
        raise
    except Exception as exc:
        # Roll back any pending ORM work and retain the detailed cause in logs.
        db.rollback()
        import logging
        logging.getLogger(__name__).exception(
            "AI recommendation generation failed | organization_id=%s | region_id=%s | domain=%s",
            organization_id,
            region_id,
            selected_domain,
        )
        raise HTTPException(
            502,
            f"AI recommendation generation failed: {type(exc).__name__}: {str(exc)[:300]}",
        ) from exc

    created = []
    try:
        for entry in recommendations[:30]:
            priority = entry["priority"]
            if priority not in {"critical", "high", "medium", "low"}:
                priority = "medium"

            recommendation = ControlRecommendation(
                organization_id=organization_id,
                subsidiary_id=None,
                region_id=region_id,
                control_code=f"AI-{organization_id}-{region_id}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{len(created) + 1}",
                title=entry["title"][:500],
                description=entry["description"],
                applicability_justification=entry["applicability_justification"],
                priority=priority,
                regulatory_reference=entry["regulatory_reference"][:500] or None,
                source_url=entry["source_url"][:500] or None,
                source_publication=entry["source_publication"][:500] or None,
                ai_provider=provider,
                ai_model=model,
                review_status="pending",
            )
            db.add(recommendation)
            created.append(recommendation)

        db.commit()
        for item in created:
            db.refresh(item)
    except Exception as exc:
        db.rollback()
        import logging
        logging.getLogger(__name__).exception(
            "Could not persist AI recommendations | organization_id=%s | region_id=%s",
            organization_id,
            region_id,
        )
        raise HTTPException(
            500,
            "AI recommendations were generated but could not be saved. Check the backend database log.",
        ) from exc

    return {
        "message": "AI recommendations generated for analyst review.",
        "count": len(created),
        "domain": selected_domain,
        "region_id": region_id,
        "recommendations": [
            {
                "id": item.id,
                "region_id": item.region_id,
                "subsidiary_id": None,
                "control_code": item.control_code,
                "title": item.title,
                "description": item.description,
                "applicability_justification": item.applicability_justification,
                "priority": item.priority,
                "regulatory_reference": item.regulatory_reference,
                "source_url": item.source_url,
                "source_publication": item.source_publication,
                "review_status": item.review_status,
            }
            for item in created
        ],
    }


@router.get("/organization/{organization_id}/recommendations")
def list_recommendations(
    organization_id: int,
    region_id: int | None = None,
    subsidiary_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_view()),
):
    check_org_access(db, current_user, organization_id)
    query = db.query(ControlRecommendation).filter(
        ControlRecommendation.organization_id == organization_id
    )
    if region_id is not None:
        query = query.filter(ControlRecommendation.region_id == region_id)
    # Legacy subsidiary_id is accepted for frontend compatibility, but AI
    # recommendations in this workflow are scoped to organization + region.

    rows = query.order_by(ControlRecommendation.generated_at.desc()).all()
    return [
        {
            "id": item.id,
            "region_id": item.region_id,
            "subsidiary_id": item.subsidiary_id,
            "control_code": item.control_code,
            "title": item.title,
            "description": item.description,
            "applicability_justification": item.applicability_justification,
            "priority": item.priority,
            "regulatory_reference": item.regulatory_reference,
            "source_url": item.source_url,
            "source_publication": item.source_publication,
            "review_status": item.review_status,
            "analyst_comments": item.analyst_comments,
            "ai_provider": item.ai_provider,
            "ai_model": item.ai_model,
            "generated_at": item.generated_at,
        }
        for item in rows
    ]


@router.post("/recommendations/{recommendation_id}/review")
def review_recommendation(
    recommendation_id: int,
    payload: RecommendationReview,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    recommendation = db.query(ControlRecommendation).filter(
        ControlRecommendation.id == recommendation_id
    ).first()

    if not recommendation:
        raise HTTPException(404, "AI recommendation not found.")

    check_org_access(db, current_user, recommendation.organization_id)

    decision = payload.decision.strip().lower()
    if decision not in {"approved", "rejected"}:
        raise HTTPException(400, "Decision must be approved or rejected.")

    if recommendation.review_status != "pending":
        raise HTTPException(409, "This recommendation has already been reviewed.")

    if decision == "approved":
        if not payload.regional_control_set_version_id:
            raise HTTPException(
                400,
                "Select a draft control set version before approving this recommendation.",
            )

        control_set, version = check_version_access(
            db,
            current_user,
            payload.regional_control_set_version_id,
        )
        check_draft(version)

        if (
            control_set.organization_id != recommendation.organization_id
            or control_set.region_id != recommendation.region_id
            or control_set.subsidiary_id != recommendation.subsidiary_id
        ):
            raise HTTPException(
                400,
                "The selected draft control set does not match this recommendation's organization and region.",
            )

        duplicate = db.query(RegionalControl).filter(
            RegionalControl.source_recommendation_id == recommendation.id
        ).first()

        if duplicate:
            raise HTTPException(
                409,
                "This recommendation has already been added to a control set.",
            )

        db.add(RegionalControl(
            regional_control_set_version_id=version.id,
            framework_requirement_id=None,
            source_recommendation_id=recommendation.id,
            control_code=recommendation.control_code or f"AI-REC-{recommendation.id}",
            category_name=None,
            control_title=recommendation.title,
            control_description=recommendation.description,
            applicability_justification=recommendation.applicability_justification,
            priority=recommendation.priority,
            is_mandatory=False,
            selection_source="ai_recommendation",
            display_order=0,
            is_active=True,
            created_by=current_user.id,
        ))

    recommendation.review_status = decision
    recommendation.analyst_comments = payload.analyst_comments
    recommendation.reviewed_by = current_user.id
    recommendation.reviewed_at = datetime.now(timezone.utc)

    db.commit()

    return {
        "message": f"Recommendation {decision}.",
        "recommendation_id": recommendation.id,
        "control_set_version_id": (
            payload.regional_control_set_version_id
            if decision == "approved"
            else None
        ),
    }


# ---------------------------------------------------------
# Excel Control Sheet Upload
# ---------------------------------------------------------

def parse_regional_control_excel(file_bytes):
    try:
        workbook = load_workbook(
            BytesIO(file_bytes),
            read_only=True,
            data_only=True
        )
        sheet = workbook.active

        headers = [
            str(value or "").strip().lower().replace(" ", "_")
            for value in next(sheet.iter_rows(min_row=1, max_row=1, values_only=True))
        ]

        aliases = {
            "type": "control_type",
            "control_category": "control_type",
            "requirement_id": "framework_requirement_id",
            "framework_id": "framework_requirement_id",
            "code": "control_code",
            "category": "category_name",
            "title": "control_title",
            "name": "control_title",
            "description": "control_description",
            "justification": "applicability_justification",
            "mandatory": "is_mandatory",
            "source": "regulatory_source",
            "reference": "source_reference",
        }

        headers = [aliases.get(h, h) for h in headers]

        rows = []
        errors = []

        for row_number, values in enumerate(
            sheet.iter_rows(min_row=2, values_only=True),
            start=2
        ):
            data = {
                headers[i]: values[i]
                for i in range(min(len(headers), len(values)))
                if headers[i]
            }

            if not any(value is not None and str(value).strip() for value in data.values()):
                continue

            control_type = str(data.get("control_type") or "").strip().lower()

            requirement_id = data.get("framework_requirement_id")

            if not control_type:
                control_type = (
                    "framework"
                    if requirement_id is not None
                    else "regional_mandatory"
                )

            if control_type in {"mandatory", "regional mandatory"}:
                control_type = "regional_mandatory"

            if control_type not in {"framework", "regional_mandatory"}:
                errors.append(f"Row {row_number}: Control Type must be framework or regional_mandatory.")
                continue

            priority = str(data.get("priority") or (
                "high" if control_type == "regional_mandatory" else "medium"
            )).strip().lower()

            if priority not in {"critical", "high", "medium", "low"}:
                errors.append(f"Row {row_number}: Invalid priority '{priority}'.")
                continue

            if control_type == "framework":
                try:
                    requirement_id = int(requirement_id)
                except (TypeError, ValueError):
                    errors.append(
                        f"Row {row_number}: Framework Requirement ID is required and must be numeric."
                    )
                    continue

                mandatory_value = str(data.get("is_mandatory") or "").strip().lower()
                is_mandatory = mandatory_value in {"yes", "true", "1", "mandatory"}

                rows.append({
                    "row_number": row_number,
                    "control_type": "framework",
                    "framework_requirement_id": requirement_id,
                    "category_name": str(data.get("category_name") or "").strip() or None,
                    "priority": priority,
                    "is_mandatory": is_mandatory,
                    "applicability_justification": str(
                        data.get("applicability_justification") or ""
                    ).strip() or None,
                })

            else:
                code = str(data.get("control_code") or "").strip()
                title = str(data.get("control_title") or "").strip()
                description = str(data.get("control_description") or "").strip()
                justification = str(
                    data.get("applicability_justification") or ""
                ).strip()

                missing = [
                    field for field, value in {
                        "Control Code": code,
                        "Control Title": title,
                        "Control Description": description,
                        "Applicability Justification": justification,
                    }.items() if not value
                ]

                if missing:
                    errors.append(
                        f"Row {row_number}: Missing {', '.join(missing)}."
                    )
                    continue

                rows.append({
                    "row_number": row_number,
                    "control_type": "regional_mandatory",
                    "control_code": code,
                    "control_title": title,
                    "control_description": description,
                    "regulatory_source": str(data.get("regulatory_source") or "").strip() or None,
                    "source_reference": str(data.get("source_reference") or "").strip() or None,
                    "applicability_justification": justification,
                    "priority": priority,
                })

        workbook.close()

        if not rows and not errors:
            errors.append("The Excel sheet contains no control rows.")

        return rows, errors

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            400,
            f"Unable to read Excel file. Check that it is a valid .xlsx workbook with column headers in the first row. Details: {str(exc)}"
        )


def validate_regional_excel_rows(db, control_set, version, rows):
    errors = []
    prepared = []
    seen_requirements = set()
    seen_mandatory_codes = set()

    for row in rows:
        row_number = row["row_number"]

        if row["control_type"] == "framework":
            requirement_id = row["framework_requirement_id"]

            if requirement_id in seen_requirements:
                errors.append(f"Row {row_number}: Duplicate Framework Requirement ID {requirement_id} in the workbook.")
                continue

            seen_requirements.add(requirement_id)

            try:
                requirement = requirement_for_org(
                    db,
                    requirement_id,
                    control_set.organization_id
                )
            except HTTPException as exc:
                errors.append(f"Row {row_number}: {exc.detail}")
                continue

            existing = db.query(RegionalControl).filter(
                RegionalControl.regional_control_set_version_id == version.id,
                RegionalControl.framework_requirement_id == requirement_id,
                RegionalControl.is_active.is_(True),
            ).first()

            if existing:
                errors.append(
                    f"Row {row_number}: Framework requirement {requirement_id} is already in this draft."
                )
                continue

            prepared.append((row, requirement))

        else:
            code = row["control_code"]

            if code in seen_mandatory_codes:
                errors.append(f"Row {row_number}: Duplicate mandatory control code '{code}' in the workbook.")
                continue

            seen_mandatory_codes.add(code)

            existing = db.query(RegionalMandatoryControl).filter(
                RegionalMandatoryControl.regional_control_set_version_id == version.id,
                RegionalMandatoryControl.control_code == code,
                RegionalMandatoryControl.is_active.is_(True),
            ).first()

            if existing:
                errors.append(
                    f"Row {row_number}: Mandatory control code '{code}' already exists in this draft."
                )
                continue

            prepared.append((row, None))

    return prepared, errors


def read_control_sheet_upload(file):
    filename = file.filename or ""

    if not filename.lower().endswith(".xlsx"):
        raise HTTPException(400, "Only .xlsx Excel files are supported.")

    file_bytes = file.file.read(10 * 1024 * 1024 + 1)

    if len(file_bytes) > 10 * 1024 * 1024:
        raise HTTPException(413, "Excel file exceeds the 10 MB upload limit.")

    if not file_bytes:
        raise HTTPException(400, "The uploaded Excel file is empty.")

    rows, errors = parse_regional_control_excel(file_bytes)

    return filename, rows, errors


@router.post("/versions/{version_id}/excel/preview")
def preview_regional_control_excel(
    version_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    control_set, version = check_version_access(
        db, current_user, version_id
    )
    check_draft(version)

    filename, rows, errors = read_control_sheet_upload(file)

    prepared, validation_errors = validate_regional_excel_rows(
        db, control_set, version, rows
    )

    errors.extend(validation_errors)

    preview = []

    for row, requirement in prepared:
        if requirement:
            preview.append({
                "row_number": row["row_number"],
                "control_type": "framework",
                "framework_requirement_id": requirement.id,
                "control_code": requirement.original_reference or f"REQ-{requirement.id}",
                "control_title": requirement.title,
                "control_description": requirement.statement or requirement.description,
                "category_name": row["category_name"],
                "priority": row["priority"],
                "is_mandatory": row["is_mandatory"],
                "applicability_justification": row["applicability_justification"],
            })
        else:
            preview.append({
                "row_number": row["row_number"],
                **row,
            })

    return {
        "filename": filename,
        "total_rows": len(rows),
        "valid_rows": len(preview),
        "error_count": len(errors),
        "valid": len(errors) == 0 and len(preview) > 0,
        "errors": errors,
        "rows": preview,
        "message": (
            "Excel preview is valid. You can now import the controls."
            if not errors and preview
            else "Correct the Excel validation errors before importing."
        ),
    }


@router.post("/versions/{version_id}/excel/import")
def import_regional_control_excel(
    version_id: int,
    file: UploadFile = File(...),
    selected_rows: str | None = Form(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    control_set, version = check_version_access(
        db, current_user, version_id
    )
    check_draft(version)

    filename, rows, errors = read_control_sheet_upload(file)
    if selected_rows:
        try:
            selected_numbers = {int(value) for value in json.loads(selected_rows)}
        except (TypeError, ValueError, json.JSONDecodeError):
            raise HTTPException(422, "Selected Excel row numbers are invalid.")
        rows = [row for row in rows if int(row.get("row_number", 0)) in selected_numbers]
        if not rows:
            raise HTTPException(422, "Select at least one valid Excel control row to import.")

    prepared, validation_errors = validate_regional_excel_rows(
        db, control_set, version, rows
    )

    errors.extend(validation_errors)

    if errors or not prepared:
        raise HTTPException(
            422,
            {
                "message": "Excel import was not saved. Correct the validation errors and upload again.",
                "errors": errors,
            },
        )

    framework_count = 0
    mandatory_count = 0

    try:
        for row, requirement in prepared:
            if requirement:
                db.add(RegionalControl(
                    regional_control_set_version_id=version.id,
                    framework_requirement_id=requirement.id,
                    control_code=requirement.original_reference or f"REQ-{requirement.id}",
                    category_name=row["category_name"],
                    control_title=requirement.title,
                    control_description=requirement.statement or requirement.description,
                    applicability_justification=row["applicability_justification"],
                    priority=row["priority"],
                    is_mandatory=row["is_mandatory"],
                    selection_source="excel",
                    display_order=framework_count,
                    is_active=True,
                    created_by=current_user.id,
                ))
                framework_count += 1
            else:
                db.add(RegionalMandatoryControl(
                    regional_control_set_version_id=version.id,
                    control_code=row["control_code"],
                    title=row["control_title"],
                    description=row["control_description"],
                    regulatory_source=row["regulatory_source"],
                    source_reference=row["source_reference"],
                    applicability_justification=row["applicability_justification"],
                    priority=row["priority"],
                    is_active=True,
                    created_by=current_user.id,
                ))
                mandatory_count += 1

        version.configuration_method = "excel"
        version.source_file_name = filename

        db.commit()

    except Exception:
        db.rollback()
        raise

    return {
        "message": "Excel controls imported successfully into the draft version.",
        "version_id": version.id,
        "source_file_name": filename,
        "framework_controls_imported": framework_count,
        "mandatory_controls_imported": mandatory_count,
        "total_controls_imported": framework_count + mandatory_count,
        "status": version.status,
        "finalized": False,
    }




@router.put("/versions/{version_id}/framework-controls/{control_id}")
def update_framework_control(
    version_id: int,
    control_id: int,
    payload: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    _, version = check_version_access(db, current_user, version_id)
    check_draft(version)

    control = db.query(RegionalControl).filter(
        RegionalControl.id == control_id,
        RegionalControl.regional_control_set_version_id == version.id,
        RegionalControl.is_active.is_(True),
    ).first()

    if not control:
        raise HTTPException(404, "Framework control not found.")

    allowed = {
        "control_code", "control_title", "control_description",
        "applicability_justification", "priority",
    }

    for field, value in payload.items():
        if field not in allowed:
            raise HTTPException(400, f"Field cannot be updated: {field}")
        if field in {"control_title", "priority"} and not str(value or "").strip():
            raise HTTPException(400, f"{field} cannot be empty.")
        setattr(control, field, value)

    db.commit()
    db.refresh(control)

    return {"message": "Framework control updated.", "control_id": control.id}


@router.put("/versions/{version_id}/mandatory-controls/{control_id}")
def update_mandatory_control(
    version_id: int,
    control_id: int,
    payload: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    _, version = check_version_access(db, current_user, version_id)
    check_draft(version)

    control = db.query(RegionalMandatoryControl).filter(
        RegionalMandatoryControl.id == control_id,
        RegionalMandatoryControl.regional_control_set_version_id == version.id,
        RegionalMandatoryControl.is_active.is_(True),
    ).first()

    if not control:
        raise HTTPException(404, "Mandatory control not found.")

    allowed = {
        "control_code", "title", "description", "regulatory_source",
        "source_reference", "applicability_justification", "priority",
    }

    for field, value in payload.items():
        if field not in allowed:
            raise HTTPException(400, f"Field cannot be updated: {field}")
        if field in {"control_code", "title", "description", "applicability_justification", "priority"} and not str(value or "").strip():
            raise HTTPException(400, f"{field} cannot be empty.")
        setattr(control, field, value)

    db.commit()
    db.refresh(control)

    return {"message": "Mandatory control updated.", "control_id": control.id}


@router.delete("/versions/{version_id}/mandatory-controls/{control_id}")
def remove_mandatory_control(
    version_id: int,
    control_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    _, version = check_version_access(db, current_user, version_id)
    check_draft(version)

    control = db.query(RegionalMandatoryControl).filter(
        RegionalMandatoryControl.id == control_id,
        RegionalMandatoryControl.regional_control_set_version_id == version.id,
        RegionalMandatoryControl.is_active.is_(True),
    ).first()

    if not control:
        raise HTTPException(404, "Mandatory control not found.")

    control.is_active = False
    db.commit()

    return {"message": "Mandatory control removed from the draft."}




def _norm_control_text(value):
    value = re.sub(r"[^a-z0-9]+", " ", str(value or "").lower())
    return " ".join(value.split())


def _excel_control_rows(file_bytes):
    try:
        workbook = load_workbook(BytesIO(file_bytes), read_only=True, data_only=True)
        sheet = workbook.active
        raw_headers = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True))
    except Exception as exc:
        raise HTTPException(400, f"Unable to read the evaluation workbook: {exc}")

    aliases = {
        "control_id": "control_code", "controlid": "control_code", "id": "control_code",
        "control_code": "control_code", "code": "control_code", "reference": "control_code",
        "control_name": "control_title", "controlname": "control_title", "name": "control_title",
        "title": "control_title", "control": "control_title",
        "description": "control_description", "control_description": "control_description",
        "statement": "control_description", "requirement": "control_description",
    }
    headers = []
    for value in raw_headers:
        key = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")
        headers.append(aliases.get(key, key))
    if not any(h in {"control_code", "control_title"} for h in headers):
        raise HTTPException(422, "The workbook must contain a Control ID/Code or Control Name/Title column.")

    rows = []
    for row_number, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
        item = {headers[i]: values[i] for i in range(min(len(headers), len(values))) if headers[i]}
        code = str(item.get("control_code") or "").strip()
        title = str(item.get("control_title") or "").strip()
        desc = str(item.get("control_description") or "").strip()
        if code or title or desc:
            rows.append({"row_number": row_number, "control_code": code, "control_title": title, "control_description": desc})
    workbook.close()
    return rows


def _similarity(left, right):
    a, b = _norm_control_text(left), _norm_control_text(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def _dedupe_control_targets(targets):
    deduped = []
    for target in targets:
        match = None
        for existing in deduped:
            same_code = bool(target.get("control_code") and existing.get("control_code") and
                             _norm_control_text(target["control_code"]) == _norm_control_text(existing["control_code"]))
            same_title = _similarity(target.get("control_title"), existing.get("control_title")) >= 0.92
            if same_code or same_title:
                match = existing
                break
        if match:
            origins = set(match.get("origin", "").split(" + "))
            origins.add(target.get("origin", ""))
            match["origin"] = " + ".join(sorted(x for x in origins if x))
            sources = set(match.get("source", "").split(" | "))
            sources.add(target.get("source", ""))
            match["source"] = " | ".join(sorted(x for x in sources if x))
            if not match.get("control_description") and target.get("control_description"):
                match["control_description"] = target["control_description"]
            priorities = {"low": 1, "medium": 2, "high": 3, "critical": 4}
            if priorities.get(str(target.get("priority", "")).lower(), 0) > priorities.get(str(match.get("priority", "")).lower(), 0):
                match["priority"] = target.get("priority")
        else:
            deduped.append(dict(target))
    return deduped


@router.post("/versions/{version_id}/assessment/compare")
def compare_evaluation_sheet(
    version_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    """Compare an uploaded evaluation workbook against approved Module 1 and Module 3 controls."""
    control_set, version = check_version_access(db, current_user, version_id)
    filename = file.filename or "evaluation.xlsx"
    if not filename.lower().endswith(".xlsx"):
        raise HTTPException(400, "Only .xlsx evaluation workbooks are supported.")
    file_bytes = file.file.read(10 * 1024 * 1024 + 1)
    if len(file_bytes) > 10 * 1024 * 1024:
        raise HTTPException(413, "Evaluation workbook exceeds the 10 MB upload limit.")
    sheet_rows = _excel_control_rows(file_bytes)

    targets = []
    # Module 1: analyst-approved AI domain/region recommendations for this subsidiary.
    rec_query = db.query(ControlRecommendation).filter(
        ControlRecommendation.organization_id == control_set.organization_id,
        ControlRecommendation.region_id == control_set.region_id,
        ControlRecommendation.review_status == "approved",
    )
    if control_set.subsidiary_id is not None:
        rec_query = rec_query.filter(ControlRecommendation.subsidiary_id == control_set.subsidiary_id)
    for rec in rec_query.all():
        targets.append({
            "key": f"ai:{rec.id}", "origin": "AI Domain & Region Mapping",
            "control_code": rec.control_code or "", "control_title": rec.title,
            "control_description": rec.description or "", "priority": rec.priority or "medium",
            "source": rec.regulatory_reference or rec.source_url or "AI recommendation",
        })

    # Module 3: framework controls selected in this version.
    framework_controls = db.query(RegionalControl).filter(
        RegionalControl.regional_control_set_version_id == version_id,
        RegionalControl.is_active.is_(True),
        RegionalControl.framework_requirement_id.isnot(None),
    ).all()
    for control in framework_controls:
        req = db.query(FrameworkRequirement).filter(FrameworkRequirement.id == control.framework_requirement_id).first()
        if not req:
            continue
        fwv = db.query(FrameworkVersion).filter(FrameworkVersion.id == req.framework_version_id).first()
        fw = db.query(Framework).filter(Framework.id == fwv.framework_id).first() if fwv else None
        targets.append({
            "key": f"framework:{control.id}", "origin": "Framework Mapping",
            "control_code": control.control_code or req.original_reference or "",
            "control_title": control.control_title or req.title,
            "control_description": control.control_description or req.statement or req.description or "",
            "priority": control.priority or "medium",
            "source": f"{fw.name if fw else 'Framework'} {fwv.version_code if fwv else ''}".strip(),
        })

    targets = _dedupe_control_targets(targets)
    covered, missing, partial = [], [], []
    used_target_keys = set()
    for row in sheet_rows:
        best = None
        best_score = 0.0
        for target in targets:
            code_match = bool(row["control_code"] and target["control_code"] and
                              _norm_control_text(row["control_code"]) == _norm_control_text(target["control_code"]))
            score = 1.0 if code_match else max(
                _similarity(row["control_title"], target["control_title"]),
                _similarity(row["control_description"], target["control_description"]),
            )
            if score > best_score:
                best, best_score = target, score
        if best and best_score >= 0.82:
            covered.append({"evaluation_row": row["row_number"], "evaluation_control": row["control_title"] or row["control_code"],
                            "matched_control": best["control_title"], "origin": best["origin"], "match_score": round(best_score, 3)})
            used_target_keys.add(best["key"])
        elif best and best_score >= 0.55:
            partial.append({"evaluation_row": row["row_number"], "evaluation_control": row["control_title"] or row["control_code"],
                            "suggested_match": best, "match_score": round(best_score, 3)})
            used_target_keys.add(best["key"])
    for target in targets:
        if target["key"] not in used_target_keys:
            missing.append(target)

    return {
        "filename": filename, "subsidiary_id": control_set.subsidiary_id,
        "evaluation_controls_found": len(sheet_rows), "reference_controls": len(targets),
        "covered_count": len(covered), "missing_count": len(missing), "partial_count": len(partial),
        "covered": covered, "partial_matches": partial, "missing_controls": missing,
        "message": "Comparison complete. Review partial matches and select missing controls before generating an updated workbook."
    }


@router.post("/versions/{version_id}/assessment/export")
def export_evaluation_sheet_with_approved_controls(
    version_id: int,
    file: UploadFile = File(...),
    selected_keys: str = Form(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _permission=Depends(require_manage()),
):
    """Preserve the uploaded workbook and append analyst-selected missing controls on a separate sheet."""
    import json as _json
    control_set, version = check_version_access(db, current_user, version_id)
    filename = file.filename or "evaluation.xlsx"
    if not filename.lower().endswith(".xlsx"):
        raise HTTPException(400, "Only .xlsx workbooks are supported.")
    data = file.file.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "Evaluation workbook exceeds the 10 MB upload limit.")
    try:
        selected = set(_json.loads(selected_keys))
    except Exception:
        raise HTTPException(422, "selected_keys must be a JSON array.")
    if not isinstance(_json.loads(selected_keys), list):
        raise HTTPException(422, "selected_keys must be a JSON array.")

    # Re-run the comparison against the exact uploaded workbook; never trust client-supplied control details.
    rows = _excel_control_rows(data)
    targets = []
    rec_query = db.query(ControlRecommendation).filter(
        ControlRecommendation.organization_id == control_set.organization_id,
        ControlRecommendation.region_id == control_set.region_id,
        ControlRecommendation.review_status == "approved",
    )
    if control_set.subsidiary_id is not None:
        rec_query = rec_query.filter(ControlRecommendation.subsidiary_id == control_set.subsidiary_id)
    for rec in rec_query.all():
        targets.append({"key": f"ai:{rec.id}", "code": rec.control_code or "", "title": rec.title,
                        "description": rec.description or "", "priority": rec.priority or "medium",
                        "source": rec.regulatory_reference or rec.source_url or "AI Domain & Region Mapping"})
    for control in db.query(RegionalControl).filter(
        RegionalControl.regional_control_set_version_id == version_id,
        RegionalControl.is_active.is_(True),
        RegionalControl.framework_requirement_id.isnot(None),
    ).all():
        req = db.query(FrameworkRequirement).filter(FrameworkRequirement.id == control.framework_requirement_id).first()
        if not req: continue
        fwv = db.query(FrameworkVersion).filter(FrameworkVersion.id == req.framework_version_id).first()
        fw = db.query(Framework).filter(Framework.id == fwv.framework_id).first() if fwv else None
        targets.append({"key": f"framework:{control.id}", "code": control.control_code or req.original_reference or "",
                        "title": control.control_title or req.title, "description": control.control_description or req.statement or req.description or "",
                        "priority": control.priority or "medium", "source": fw.name if fw else "Framework Mapping"})
    targets = _dedupe_control_targets(targets)
    missing = []
    for target in targets:
        if target["key"] not in selected: continue
        # Avoid adding a control that is already represented in the uploaded sheet.
        already = any(
            (target["code"] and row["control_code"] and _norm_control_text(target["code"]) == _norm_control_text(row["control_code"])) or
            _similarity(target["title"], row["control_title"]) >= 0.82
            for row in rows
        )
        if not already: missing.append(target)
    if not missing:
        raise HTTPException(422, "No selected missing controls remain to append. Re-run comparison or select valid missing controls.")

    workbook = load_workbook(BytesIO(data))
    sheet_name = "Approved Missing Controls"
    if sheet_name in workbook.sheetnames:
        del workbook[sheet_name]
    sheet = workbook.create_sheet(sheet_name)
    sheet.append(["Control ID", "Control Name", "Description", "Priority", "Source", "Added By"])
    for item in missing:
        sheet.append([item["code"], item["title"], item["description"], item["priority"], item["source"], f"Analyst-approved"])
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    output.seek(0)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", filename.rsplit(".", 1)[0])
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}_updated.xlsx"'}
    )
