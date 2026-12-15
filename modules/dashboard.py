from math import ceil

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, case
from sqlalchemy.orm import Session

from database import get_db
from models import (
    Assessment,
    Organization,
    OrganizationRegion,
    OrganizationUserAssignment,
    Subsidiary,
    SubsidiaryUserAssignment,
    RegionalControlSet,
    RegionalControlSetVersion,
    RegionalControl,
    RegionalMandatoryControl,
    Framework,
    FrameworkVersion,
    FrameworkRequirement,
    User,
)
from services.permission_service import require_permission


router = APIRouter(
    prefix="/api/v1/dashboard",
    tags=["Platform Dashboard"],
)

PLATFORM_ROLES = {"platform_super_admin", "platform_admin"}
ORGANIZATION_ROLES = {"grc_manager", "grc_analyst", "viewer"}


def get_accessible_organizations(db: Session, user: User):
    roles = {role.name for role in user.roles}
    query = db.query(Organization)

    if roles.intersection(PLATFORM_ROLES):
        return query

    if roles.intersection(ORGANIZATION_ROLES):
        assigned = (
            db.query(OrganizationUserAssignment.organization_id)
            .filter(
                OrganizationUserAssignment.user_id == user.id,
                OrganizationUserAssignment.is_active.is_(True),
            )
        )
        return query.filter(
            Organization.id.in_(assigned),
            Organization.is_active.is_(True),
        )

    if "reviewer" in roles:
        assigned = (
            db.query(Assessment.organization_id)
            .filter(Assessment.assigned_reviewer_id == user.id)
            .distinct()
        )
        return query.filter(
            Organization.id.in_(assigned),
            Organization.is_active.is_(True),
        )

    return query.filter(Organization.id == -1)


def get_assessment_query(
    db: Session,
    user: User,
    organization_ids: list[int],
):
    query = db.query(Assessment).filter(
        Assessment.organization_id.in_(organization_ids)
    )

    roles = {role.name for role in user.roles}

    if roles.intersection(PLATFORM_ROLES):
        return query

    if "grc_manager" in roles:
        return query

    if "grc_analyst" in roles:
        return query.filter(
            Assessment.assigned_analyst_id == user.id
        )

    if "reviewer" in roles:
        return query.filter(
            Assessment.assigned_reviewer_id == user.id
        )

    return query.filter(Assessment.id == -1)


def classify_assessments(rows):
    result = {
        "total": 0,
        "draft": 0,
        "in_progress": 0,
        "pending_review": 0,
        "completed": 0,
        "other": 0,
    }

    for raw_status, raw_count in rows:
        status_value = (
            str(raw_status or "")
            .strip()
            .lower()
            .replace("-", "_")
            .replace(" ", "_")
        )
        count = int(raw_count or 0)
        result["total"] += count

        if status_value == "draft":
            result["draft"] += count
        elif status_value == "in_progress":
            result["in_progress"] += count
        elif status_value == "pending_review":
            result["pending_review"] += count
        elif status_value == "completed":
            result["completed"] += count
        else:
            result["other"] += count

    return result


@router.get("/summary")
def get_dashboard_summary(
    q: str | None = Query(default=None, max_length=150),
    organization_id: int | None = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("organizations.view")
    ),
):
    accessible_query = get_accessible_organizations(
        db, current_user
    )

    if organization_id is not None:
        accessible_query = accessible_query.filter(
            Organization.id == organization_id
        )

    organization_total = accessible_query.count()

    organization_active = accessible_query.filter(
        Organization.is_active.is_(True)
    ).count()

    organization_inactive = (
        organization_total - organization_active
    )

    organization_ids = [
        row[0]
        for row in accessible_query.with_entities(
            Organization.id
        ).all()
    ]

    subsidiary_total = 0
    subsidiary_active = 0
    subsidiary_by_org = {}

    if organization_ids:
        subsidiary_rows = (
            db.query(
                Subsidiary.organization_id,
                func.count(Subsidiary.id),
                func.sum(
                    case(
                        (Subsidiary.is_active.is_(True), 1),
                        else_=0,
                    )
                ),
            )
            .filter(
                Subsidiary.organization_id.in_(organization_ids)
            )
            .group_by(Subsidiary.organization_id)
            .all()
        )

        for org_id, total, active in subsidiary_rows:
            total = int(total or 0)
            active = int(active or 0)

            subsidiary_by_org[org_id] = {
                "total": total,
                "active": active,
            }

            subsidiary_total += total
            subsidiary_active += active


    control_set_query = (
        db.query(RegionalControlSet)
        .filter(
            RegionalControlSet.organization_id.in_(organization_ids),
            RegionalControlSet.is_active.is_(True),
        )
    ) if organization_ids else None

    control_set_total = control_set_query.count() if control_set_query is not None else 0

    control_set_finalized = (
        control_set_query.filter(
            func.lower(RegionalControlSet.status) == "finalized"
        ).count()
        if control_set_query is not None else 0
    )

    control_set_draft = (
        control_set_query.filter(
            func.lower(RegionalControlSet.status) == "draft"
        ).count()
        if control_set_query is not None else 0
    )

    latest_version_ids = (
        db.query(RegionalControlSetVersion.id)
        .join(
            RegionalControlSet,
            RegionalControlSet.id == RegionalControlSetVersion.regional_control_set_id,
        )
        .filter(
            RegionalControlSet.organization_id.in_(organization_ids),
            RegionalControlSet.is_active.is_(True),
            RegionalControlSetVersion.version_number == RegionalControlSet.current_version_number,
        )
        .subquery()
    ) if organization_ids else None

    framework_control_count = (
        db.query(func.count(RegionalControl.id))
        .filter(
            RegionalControl.regional_control_set_version_id.in_(
                db.query(latest_version_ids.c.id)
            ),
            RegionalControl.is_active.is_(True),
        )
        .scalar() or 0
    ) if latest_version_ids is not None else 0

    additional_control_count = (
        db.query(func.count(RegionalMandatoryControl.id))
        .filter(
            RegionalMandatoryControl.regional_control_set_version_id.in_(
                db.query(latest_version_ids.c.id)
            ),
            RegionalMandatoryControl.is_active.is_(True),
        )
        .scalar() or 0
    ) if latest_version_ids is not None else 0

    total_control_count = framework_control_count + additional_control_count

    frameworks_in_use = (
        db.query(func.count(func.distinct(Framework.id)))
        .select_from(RegionalControl)
        .join(
            FrameworkRequirement,
            FrameworkRequirement.id == RegionalControl.framework_requirement_id,
        )
        .join(
            FrameworkVersion,
            FrameworkVersion.id == FrameworkRequirement.framework_version_id,
        )
        .join(
            Framework,
            Framework.id == FrameworkVersion.framework_id,
        )
        .filter(
            RegionalControl.regional_control_set_version_id.in_(
                db.query(latest_version_ids.c.id)
            ),
            RegionalControl.is_active.is_(True),
            FrameworkRequirement.is_active.is_(True),
            FrameworkVersion.is_active.is_(True),
            Framework.is_active.is_(True),
        )
        .scalar() or 0
    ) if latest_version_ids is not None else 0
    regional_overview = []

    if organization_ids:
        regions = (
            db.query(OrganizationRegion)
            .filter(
                OrganizationRegion.organization_id.in_(organization_ids),
                OrganizationRegion.is_active.is_(True),
            )
            .order_by(OrganizationRegion.region_name)
            .all()
        )

        for region in regions:
            subsidiaries_in_region = (
                db.query(Subsidiary)
                .filter(
                    Subsidiary.organization_id.in_(organization_ids),
                    Subsidiary.region_id == region.id,
                )
                .order_by(Subsidiary.name)
                .all()
            )

            regional_sets = (
                db.query(RegionalControlSet)
                .filter(
                    RegionalControlSet.organization_id.in_(organization_ids),
                    RegionalControlSet.region_id == region.id,
                    RegionalControlSet.is_active.is_(True),
                )
                .all()
            )

            regional_set_ids = [item.id for item in regional_sets]

            version_ids = (
                db.query(RegionalControlSetVersion.id)
                .join(
                    RegionalControlSet,
                    RegionalControlSet.id == RegionalControlSetVersion.regional_control_set_id,
                )
                .filter(
                    RegionalControlSet.id.in_(regional_set_ids),
                    RegionalControlSetVersion.version_number == RegionalControlSet.current_version_number,
                )
                .all()
            ) if regional_set_ids else []

            version_id_values = [row[0] for row in version_ids]

            regional_framework_controls = 0
            regional_additional_controls = 0
            regional_frameworks = 0

            if version_id_values:
                regional_framework_controls = (
                    db.query(func.count(RegionalControl.id))
                    .filter(
                        RegionalControl.regional_control_set_version_id.in_(version_id_values),
                        RegionalControl.is_active.is_(True),
                    )
                    .scalar() or 0
                )

                regional_additional_controls = (
                    db.query(func.count(RegionalMandatoryControl.id))
                    .filter(
                        RegionalMandatoryControl.regional_control_set_version_id.in_(version_id_values),
                        RegionalMandatoryControl.is_active.is_(True),
                    )
                    .scalar() or 0
                )

                regional_frameworks = (
                    db.query(func.count(func.distinct(Framework.id)))
                    .select_from(RegionalControl)
                    .join(
                        FrameworkRequirement,
                        FrameworkRequirement.id == RegionalControl.framework_requirement_id,
                    )
                    .join(
                        FrameworkVersion,
                        FrameworkVersion.id == FrameworkRequirement.framework_version_id,
                    )
                    .join(
                        Framework,
                        Framework.id == FrameworkVersion.framework_id,
                    )
                    .filter(
                        RegionalControl.regional_control_set_version_id.in_(version_id_values),
                        RegionalControl.is_active.is_(True),
                        FrameworkRequirement.is_active.is_(True),
                        FrameworkVersion.is_active.is_(True),
                        Framework.is_active.is_(True),
                    )
                    .scalar() or 0
                )

            regional_overview.append({
                "region_id": region.id,
                "region_name": region.region_name,
                "subsidiaries": {
                    "total": len(subsidiaries_in_region),
                    "active": sum(1 for item in subsidiaries_in_region if item.is_active),
                    "names": [item.name for item in subsidiaries_in_region],
                    "items": [
                        {
                            "id": item.id,
                            "name": item.name,
                            "is_active": item.is_active,
                            "assessments": classify_assessments(
                                get_assessment_query(db, current_user, organization_ids)
                                .filter(Assessment.subsidiary_id == item.id)
                                .with_entities(
                                    Assessment.status,
                                    func.count(Assessment.id),
                                )
                                .group_by(Assessment.status)
                                .all()
                            ),
                        }
                        for item in subsidiaries_in_region
                    ],
                },
                "regional_control_sets": {
                    "total": len(regional_sets),
                    "finalized": sum(
                        1 for item in regional_sets
                        if (item.status or "").lower() == "finalized"
                    ),
                    "draft": sum(
                        1 for item in regional_sets
                        if (item.status or "").lower() == "draft"
                    ),
                },
                "controls": {
                    "total": regional_framework_controls + regional_additional_controls,
                    "framework_based": regional_framework_controls,
                    "additional": regional_additional_controls,
                },
                "frameworks_in_use": {
                    "total": regional_frameworks,
                },
            })
    assigned_subsidiary_count = (
        db.query(func.count(func.distinct(SubsidiaryUserAssignment.subsidiary_id)))
        .filter(
            SubsidiaryUserAssignment.user_id == current_user.id,
            SubsidiaryUserAssignment.is_active.is_(True),
            SubsidiaryUserAssignment.organization_id.in_(organization_ids),
        )
        .scalar()
        or 0
    ) if organization_ids else 0
    assessment_query = get_assessment_query(
        db,
        current_user,
        organization_ids,
    ) if organization_ids else None

    assessment_summary = classify_assessments(
        assessment_query.with_entities(
            Assessment.status,
            func.count(Assessment.id),
        ).group_by(Assessment.status).all()
    ) if assessment_query is not None else classify_assessments([])

    assessment_by_org = {}

    if assessment_query is not None:
        rows = (
            assessment_query.with_entities(
                Assessment.organization_id,
                Assessment.status,
                func.count(Assessment.id),
            )
            .group_by(
                Assessment.organization_id,
                Assessment.status,
            )
            .all()
        )

        for org_id, status_value, count in rows:
            assessment_by_org.setdefault(org_id, []).append(
                (status_value, count)
            )

    filtered_query = accessible_query

    if q and q.strip():
        term = f"%{q.strip()}%"
        filtered_query = filtered_query.filter(
            Organization.name.ilike(term)
            | Organization.organization_code.ilike(term)
            | Organization.industry.ilike(term)
        )

    matching_total = filtered_query.count()
    total_pages = (
        ceil(matching_total / page_size)
        if matching_total else 0
    )

    organizations = (
        filtered_query
        .order_by(Organization.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    organization_items = []

    for organization in organizations:
        subsidiary_data = subsidiary_by_org.get(
            organization.id,
            {"total": 0, "active": 0},
        )

        organization_items.append({
            "id": organization.id,
            "organization_code": organization.organization_code,
            "name": organization.name,
            "industry": organization.industry,
            "is_active": organization.is_active,
            "subsidiaries": subsidiary_data,
            "assessments": classify_assessments(
                assessment_by_org.get(organization.id, [])
            ),
            "compliance_status": None,
            "risk_level": None,
        })

    return {
        "summary": {
            "organizations": {
                "total": organization_total,
                "active": organization_active,
                "inactive": organization_inactive,
            },
            "subsidiaries": {
                "total": subsidiary_total,
                "active": subsidiary_active,
                "inactive": subsidiary_total - subsidiary_active,
            },
            "assigned_subsidiaries": {
                "total": assigned_subsidiary_count,
            },
            "assigned_subsidiaries": {
                "total": assigned_subsidiary_count,
            },
            "regional_control_sets": {
                "total": control_set_total,
                "finalized": control_set_finalized,
                "draft": control_set_draft,
            },
            "controls": {
                "total": total_control_count,
                "framework_based": framework_control_count,
                "additional": additional_control_count,
            },
            "frameworks_in_use": {
                "total": frameworks_in_use,
            },
            "regional_overview": regional_overview,            "compliance": {
                "available": False,
                "status": "not_calculated",
            },
            "risk": {
                "available": False,
                "status": "not_calculated",
            },
        },
        "organizations": organization_items,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total_items": matching_total,
            "total_pages": total_pages,
        },
    }




