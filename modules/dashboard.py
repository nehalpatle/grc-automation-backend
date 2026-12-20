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
    AssessmentWorkflow,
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

    # Organization-wide control evaluation aggregation. Each assessment contributes
    # its saved control scope once; the latest persisted evaluation run supplies
    # the status of each control.
    control_metrics = {"total": 0, "met": 0, "not_confirmed": 0, "partially_confirmed": 0}
    regional_control_metrics = {}
    regional_framework_coverage = {}

    # Start with the complete active framework catalogue available to this
    # organization. This keeps frameworks with no assessment data visible.
    framework_coverage = {}
    framework_by_id = {}
    framework_by_name = {}
    requirement_framework_map = {}
    version_framework_map = {}
    if organization_ids:
        catalogue_rows = (
            db.query(Framework, FrameworkVersion)
            .outerjoin(FrameworkVersion, FrameworkVersion.framework_id == Framework.id)
            .filter(
                Framework.is_active.is_(True),
                (Framework.organization_id.is_(None) | Framework.organization_id.in_(organization_ids)),
            )
            .all()
        )
        for framework, version in catalogue_rows:
            framework_by_id[framework.id] = framework
            framework_by_name.setdefault(str(framework.name or "").strip().casefold(), framework)
            framework_coverage.setdefault(framework.id, {
                "framework_id": framework.id,
                "name": framework.name,
                "total": 0,
                "met": 0,
                "partially_confirmed": 0,
                "not_confirmed": 0,
            })
            if version:
                version_framework_map[version.id] = framework.id

        requirement_rows = (
            db.query(FrameworkRequirement.id, FrameworkVersion.framework_id)
            .join(FrameworkVersion, FrameworkVersion.id == FrameworkRequirement.framework_version_id)
            .join(Framework, Framework.id == FrameworkVersion.framework_id)
            .filter(
                Framework.is_active.is_(True),
                (Framework.organization_id.is_(None) | Framework.organization_id.in_(organization_ids)),
            )
            .all()
        )
        requirement_framework_map = {requirement_id: framework_id for requirement_id, framework_id in requirement_rows}
        # Initialize every active framework for every region so region dashboards
        # can show the full catalogue with zero/Not assessed where appropriate.
        for region in regional_overview:
            regional_framework_coverage[region["region_id"]] = {
                framework_id: {**item, "total": 0, "met": 0, "partially_confirmed": 0, "not_confirmed": 0}
                for framework_id, item in framework_coverage.items()
            }

    open_gap_items = []
    completed_action_items = []

    if organization_ids:
        workflow_rows = (
            db.query(Assessment, AssessmentWorkflow)
            .join(AssessmentWorkflow, AssessmentWorkflow.assessment_id == Assessment.id)
            .filter(Assessment.organization_id.in_(organization_ids))
            .all()
        )
        for assessment, workflow in workflow_rows:
            controls = workflow.controls or []
            runs = workflow.evaluation_runs or []
            latest_results = runs[-1].get("results", []) if runs and isinstance(runs[-1], dict) else []
            result_by_control = {str(item.get("control") or "").strip().casefold(): item
                                 for item in latest_results if isinstance(item, dict)}
            region_key = assessment.region_id
            region_bucket = regional_control_metrics.setdefault(region_key, {"total": 0, "met": 0, "not_confirmed": 0, "partially_confirmed": 0})
            for control in controls:
                if not isinstance(control, dict):
                    continue
                control_id = str(control.get("control") or control.get("control_id") or control.get("id") or "").strip()
                if not control_id:
                    continue
                result = result_by_control.get(control_id.casefold(), {})
                raw_status = str(result.get("status") or result.get("overall_status") or result.get("compliance_status") or "").strip().upper().replace("_", " ")
                # Evaluator payloads can contain rule/operation section statuses.
                if not raw_status:
                    sections = [result.get(k, {}).get("status", "") for k in ("rule", "operation") if isinstance(result.get(k), dict)]
                    section_statuses = [str(x).upper().replace("_", " ") for x in sections if x]
                    if section_statuses:
                        raw_status = "CONFIRMED" if all(x == "CONFIRMED" for x in section_statuses) else ("PARTIALLY CONFIRMED" if "PARTIALLY CONFIRMED" in section_statuses or "CONFIRMED" in section_statuses else "NOT CONFIRMED")
                control_metrics["total"] += 1
                region_bucket["total"] += 1
                status_key = None
                if raw_status in {"CONFIRMED", "MET", "COMPLIANT"}:
                    status_key = "met"
                elif raw_status in {"PARTIALLY CONFIRMED", "PARTIAL", "PARTIALLY MET"}:
                    status_key = "partially_confirmed"
                elif raw_status in {"NOT CONFIRMED", "NOT MET", "NON COMPLIANT", "NON-COMPLIANT"}:
                    status_key = "not_confirmed"
                if status_key:
                    control_metrics[status_key] += 1
                    region_bucket[status_key] += 1
                detail = {"assessment_id": assessment.id, "assessment_name": assessment.assessment_name, "region_id": assessment.region_id, "subsidiary_id": assessment.subsidiary_id, "control_id": control_id, "control_title": control.get("title") or control.get("control_title") or control_id, "status": raw_status or "NOT EVALUATED", "criticality": str(control.get("criticality") or control.get("assumed_risk") or "medium").lower()}
                if status_key in {"not_confirmed", "partially_confirmed"}:
                    open_gap_items.append(detail)
                elif status_key == "met":
                    completed_action_items.append(detail)

                # Resolve the framework at control level first. Regional control
                # sets can contain controls from several frameworks in one assessment,
                # so Assessment.framework_version_id is only a legacy fallback.
                framework_id = None
                requirement_id = control.get("framework_requirement_id")
                try:
                    requirement_id = int(requirement_id) if requirement_id is not None else None
                except (TypeError, ValueError):
                    requirement_id = None
                if requirement_id is not None:
                    framework_id = requirement_framework_map.get(requirement_id)
                if framework_id is None:
                    raw_version_id = control.get("framework_version_id")
                    try:
                        raw_version_id = int(raw_version_id) if raw_version_id is not None else None
                    except (TypeError, ValueError):
                        raw_version_id = None
                    if raw_version_id is not None:
                        framework_id = version_framework_map.get(raw_version_id)
                if framework_id is None:
                    framework_label = str(control.get("framework") or control.get("framework_name") or "").strip()
                    matched_framework = framework_by_name.get(framework_label.casefold()) if framework_label else None
                    framework_id = matched_framework.id if matched_framework else None
                if framework_id is None and assessment.framework_version_id:
                    framework_id = version_framework_map.get(assessment.framework_version_id)

                if framework_id in framework_coverage:
                    bucket = framework_coverage[framework_id]
                    bucket["total"] += 1
                    if status_key == "met":
                        bucket["met"] += 1
                    elif status_key == "partially_confirmed":
                        bucket["partially_confirmed"] += 1
                    elif status_key == "not_confirmed":
                        bucket["not_confirmed"] += 1
                    regional_bucket = regional_framework_coverage.get(region_key, {}).get(framework_id)
                    if regional_bucket is not None:
                        regional_bucket["total"] += 1
                        if status_key == "met":
                            regional_bucket["met"] += 1
                        elif status_key == "partially_confirmed":
                            regional_bucket["partially_confirmed"] += 1
                        elif status_key == "not_confirmed":
                            regional_bucket["not_confirmed"] += 1

    total_requirements = control_metrics["total"]
    compliance_percent = round(control_metrics["met"] / total_requirements * 100, 1) if total_requirements else 0
    risk_percent = round(control_metrics["not_confirmed"] / total_requirements * 100, 1) if total_requirements else 0
    regional_compliance = []
    for region in regional_overview:
        counts = regional_control_metrics.get(region["region_id"], {"total": 0, "met": 0, "not_confirmed": 0, "partially_confirmed": 0})
        region_framework_items = [
            {**item,
             "coverage_percent": round(item["met"] / item["total"] * 100, 1) if item["total"] else 0,
             "assessment_status": "assessed" if item["total"] else "not_assessed",
             "not_assessed": item["total"] == 0}
            for item in regional_framework_coverage.get(region["region_id"], {}).values()
        ]
        regional_compliance.append({**region, "control_metrics": counts, "framework_coverage": region_framework_items})
    framework_coverage_items = [{**item, "coverage_percent": round(item["met"] / item["total"] * 100, 1) if item["total"] else 0, "assessment_status": "assessed" if item["total"] else "not_assessed", "not_assessed": item["total"] == 0} for item in framework_coverage.values()]
    priority = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    open_gap_items.sort(key=lambda item: (priority.get(item["criticality"], 4), item["control_id"]))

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
            "regional_overview": regional_overview,            "compliance": {"available": total_requirements > 0, "percent": compliance_percent, "met": control_metrics["met"], "total": total_requirements},
            "risk": {"available": total_requirements > 0, "percent": risk_percent, "not_confirmed": control_metrics["not_confirmed"], "total": total_requirements},
            "control_metrics": control_metrics,
            "open_gaps": {"total": control_metrics["not_confirmed"] + control_metrics["partially_confirmed"], "items": open_gap_items},
            "completed_actions": {"total": control_metrics["met"], "items": completed_action_items},
            "regional_compliance": regional_compliance,
            "framework_coverage": framework_coverage_items,
        },
        "organizations": organization_items,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total_items": matching_total,
            "total_pages": total_pages,
        },
    }




