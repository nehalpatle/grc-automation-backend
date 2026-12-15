import io
import json
import hashlib
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from openpyxl import Workbook, load_workbook
from starlette.datastructures import UploadFile as StarletteUploadFile

from database import get_db
from modules.auth import get_current_user
from modules.assessments import _get_accessible
from services.organization_access_service import get_user_role_names, is_platform_admin
from models import User, AssessmentWorkflow, AssessmentEvidenceFile

router = APIRouter(prefix="/api/v1/assessments", tags=["Assessment Workflow"])


def _now():
    return datetime.now(timezone.utc).isoformat()


def _require_editor(user: User):
    roles = get_user_role_names(user)
    if not is_platform_admin(user) and not roles.intersection({"grc_manager", "grc_analyst"}):
        raise HTTPException(403, "Only a GRC Manager, GRC Analyst or Platform Admin can modify assessment workflow data.")


def _workflow(db: Session, assessment_id: int) -> AssessmentWorkflow:
    row = db.query(AssessmentWorkflow).filter(AssessmentWorkflow.assessment_id == assessment_id).first()
    if row:
        return row
    row = AssessmentWorkflow(assessment_id=assessment_id, scope_version=1, controls=[], control_changes=[], evidence_records=[], evaluation_runs=[], improvement_plans=[])
    db.add(row)
    db.flush()
    return row


def _control_number(item: dict, index: int) -> str:
    return str(item.get("control") or item.get("control_number") or item.get("control_code") or item.get("reference") or f"CTRL-{index:03d}").strip()


def _normalise_controls(items: list[dict]) -> list[dict]:
    result, seen = [], set()
    for i, item in enumerate(items, 1):
        if not isinstance(item, dict):
            continue
        number = _control_number(item, i)
        key = number.casefold()
        if not number or key in seen:
            continue
        seen.add(key)
        title = str(item.get("title") or item.get("control_name") or item.get("name") or item.get("control_title") or number).strip()
        requirement = str(item.get("requirement") or item.get("rule") or item.get("statement") or item.get("control_requirement") or item.get("description") or "").strip()
        operation = str(item.get("operation") or item.get("operation_text") or item.get("control_operation") or item.get("implementation_guidance") or "").strip()
        rule = str(item.get("control_rule") or item.get("rule_text") or item.get("rule") or "").strip()
        result.append({
            "control": number,
            "title": title,
            "requirement": requirement,
            "rule": rule or requirement,
            "operation": operation,
            "criticality": str(item.get("criticality") or item.get("priority") or "medium").lower(),
            "framework": str(item.get("framework") or item.get("framework_name") or ""),
            "framework_id": item.get("framework_id"),
            "framework_version_id": item.get("framework_version_id"),
            "framework_version": str(item.get("framework_version") or item.get("version") or ""),
            "control_key": str(item.get("control_key") or ""),
            "source": str(item.get("source") or item.get("selection_source") or "manual"),
            "framework_requirement_id": item.get("framework_requirement_id"),
            "notes": str(item.get("notes") or item.get("applicability_justification") or ""),
        })
    return result


def _controls_workbook(assessment, controls):
    """Build evaluator input from the assessment's saved control scope."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Evaluation Controls"
    ws.append(["Framework Version", "Control Number", "Rule Requirement", "Operation Requirement", "Criticality"])
    for control in controls:
        number = str(control.get("control") or control.get("control_number") or "").strip()
        if not number:
            continue
        rule = str(control.get("rule") or control.get("requirement") or "").strip()
        operation = str(control.get("operation") or "").strip()
        if not rule and not operation:
            continue
        criticality = str(control.get("criticality") or "medium").lower()
        if criticality not in {"critical", "high", "medium", "low"}:
            criticality = "medium"
        ws.append([str(assessment.framework_version_id), number, rule, operation, criticality])
    if ws.max_row < 2:
        raise HTTPException(422, "The saved assessment controls do not contain an evaluable rule or operation.")
    stream = io.BytesIO()
    wb.save(stream)
    stream.seek(0)
    return stream


class ControlsPayload(BaseModel):
    controls: list[dict[str, Any]] = Field(min_length=1)
    reason: str | None = None


class EvaluationPayload(BaseModel):
    scope_version: int | None = None
    entity: str | None = None
    version: str | None = None
    controls: list[dict[str, Any]] = Field(default_factory=list)
    results: list[dict[str, Any]] = Field(default_factory=list)
    evidence_files: list[str] = Field(default_factory=list)
    status: str = "ai_completed"


class EvaluationUpdatePayload(BaseModel):
    results: list[dict[str, Any]] = Field(min_length=1)
    status: str = "approved"


class EvidenceManifestPayload(BaseModel):
    files: list[dict[str, Any]] = Field(default_factory=list)
    stage: str = "uploaded"


@router.get("/{assessment_id}/workflow")
def get_assessment_workflow(assessment_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    assessment = _get_accessible(db, current_user, assessment_id)
    # Legacy assessments may have been created before region propagation was
    # wired into the subsidiary workspace. Resolve their region from the
    # authoritative subsidiary record instead of asking the analyst to reselect it.
    if not assessment.region_id and assessment.subsidiary_id:
        from models import Subsidiary
        subsidiary = db.query(Subsidiary).filter(
            Subsidiary.id == assessment.subsidiary_id,
            Subsidiary.organization_id == assessment.organization_id,
        ).first()
        if subsidiary and subsidiary.region_id:
            assessment.region_id = subsidiary.region_id
    row = _workflow(db, assessment.id)
    db.commit()
    return {
        "assessment_id": assessment.id,
        "assessment_code": assessment.assessment_code,
        "assessment_name": assessment.assessment_name,
        "organization_id": assessment.organization_id,
        "region_id": assessment.region_id,
        "subsidiary_id": assessment.subsidiary_id,
        "framework_version_id": assessment.framework_version_id,
        "scope_version": row.scope_version,
        "controls": row.controls or [],
        "control_changes": row.control_changes or [],
        "evidence_records": row.evidence_records or [],
        "evaluation_runs": row.evaluation_runs or [],
        "improvement_plans": row.improvement_plans or [],
        "updated_at": row.updated_at,
    }


@router.put("/{assessment_id}/workflow/controls")
def save_assessment_controls(assessment_id: int, payload: ControlsPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    assessment = _get_accessible(db, current_user, assessment_id)
    _require_editor(current_user)
    new_controls = _normalise_controls(payload.controls)
    if not new_controls:
        raise HTTPException(422, "At least one valid control is required.")
    row = _workflow(db, assessment.id)
    old_controls = row.controls or []
    old_by = {str(c.get("control", "")).casefold(): c for c in old_controls}
    new_by = {str(c.get("control", "")).casefold(): c for c in new_controls}
    changes = []
    for key, value in new_by.items():
        if key not in old_by:
            changes.append({"type": "added", "control": value["control"], "old": None, "new": value, "reason": payload.reason or "Control scope updated", "changed_by": current_user.id, "changed_at": _now()})
        elif old_by[key] != value:
            changes.append({"type": "edited", "control": value["control"], "old": old_by[key], "new": value, "reason": payload.reason or "Control details updated", "changed_by": current_user.id, "changed_at": _now()})
    for key, value in old_by.items():
        if key not in new_by:
            changes.append({"type": "removed", "control": value.get("control"), "old": value, "new": None, "reason": payload.reason or "Control removed from assessment scope", "changed_by": current_user.id, "changed_at": _now()})
    if changes:
        row.scope_version = int(row.scope_version or 1) + (1 if old_controls else 0)
        row.control_changes = (row.control_changes or []) + changes
    row.controls = new_controls
    db.commit()
    return {"message": "Assessment controls saved.", "assessment_id": assessment.id, "scope_version": row.scope_version, "control_count": len(new_controls), "changes_recorded": len(changes), "controls": new_controls}


@router.post("/{assessment_id}/workflow/client-controls.xlsx")
def export_client_controls(assessment_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    assessment = _get_accessible(db, current_user, assessment_id)
    row = _workflow(db, assessment.id)
    controls = row.controls or []
    if not controls:
        raise HTTPException(409, "Select and save assessment controls before exporting the client workbook.")
    wb = Workbook()
    ws = wb.active
    ws.title = "Control Requirements"
    from models import Organization, Subsidiary
    from models.organization_region import OrganizationRegion
    organization = db.query(Organization).filter(Organization.id == assessment.organization_id).first()
    subsidiary = db.query(Subsidiary).filter(Subsidiary.id == assessment.subsidiary_id).first() if assessment.subsidiary_id else None
    region = db.query(OrganizationRegion).filter(OrganizationRegion.id == assessment.region_id).first() if assessment.region_id else None
    ws.append(["Assessment Code", assessment.assessment_code])
    ws.append(["Assessment", assessment.assessment_name])
    ws.append(["Organization", organization.name if organization else str(assessment.organization_id)])
    ws.append(["Region", region.region_name if region else "Not specified"])
    ws.append(["Subsidiary", subsidiary.name if subsidiary else "Organization-wide"])
    ws.append(["Scope Version", row.scope_version])
    ws.append([])
    ws.append(["Control Number", "Control Name", "Control Requirement", "Control Operation", "Control Rule"])
    for c in controls:
        ws.append([c.get("control"), c.get("title"), c.get("requirement"), c.get("operation"), c.get("rule")])
    ws.freeze_panes = "A9"
    ws.auto_filter.ref = f"A8:E{ws.max_row}"
    for cell in ws[8]:
        cell.font = cell.font.copy(bold=True)
    for col, width in {"A": 20, "B": 38, "C": 65, "D": 55, "E": 55}.items():
        ws.column_dimensions[col].width = width
    stream = io.BytesIO()
    wb.save(stream)
    stream.seek(0)
    subsidiary_slug = (subsidiary.name if subsidiary else "Organization-wide").strip().replace(" ", "_")
    filename = f"{assessment.assessment_code}_{subsidiary_slug}_Controls_V{row.scope_version}.xlsx"
    return StreamingResponse(stream, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/{assessment_id}/workflow/evidence-manifest")
def save_evidence_manifest(assessment_id: int, payload: EvidenceManifestPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    assessment = _get_accessible(db, current_user, assessment_id)
    _require_editor(current_user)
    row = _workflow(db, assessment.id)
    now = _now()
    existing = row.evidence_records or []
    for item in payload.files:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        existing.append({**item, "stage": payload.stage, "uploaded_by": current_user.id, "uploaded_at": now})
    row.evidence_records = existing
    db.commit()
    return {"message": "Evidence upload manifest saved.", "file_count": len(existing)}


@router.post("/{assessment_id}/workflow/evidence-files")
async def upload_assessment_evidence_files(
    assessment_id: int,
    files: list[UploadFile] = File(...),
    stage: str = Form("evidence_upload"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assessment = _get_accessible(db, current_user, assessment_id)
    _require_editor(current_user)
    if len(files) > 30:
        raise HTTPException(400, "Maximum 30 evidence files can be uploaded at once.")
    total = 0
    saved = []
    for upload in files:
        if not upload.filename:
            continue
        content = await upload.read()
        if len(content) > 20 * 1024 * 1024:
            raise HTTPException(413, f"{upload.filename} exceeds the 20 MB file limit.")
        total += len(content)
        if total > 100 * 1024 * 1024:
            raise HTTPException(413, "Combined evidence upload exceeds 100 MB.")
        digest = hashlib.sha256(content).hexdigest()
        existing = db.query(AssessmentEvidenceFile).filter(AssessmentEvidenceFile.assessment_id == assessment.id, AssessmentEvidenceFile.sha256 == digest).first()
        if existing:
            saved.append({"id": existing.id, "name": existing.file_name, "sha256": digest, "duplicate": True})
            continue
        item = AssessmentEvidenceFile(assessment_id=assessment.id, file_name=upload.filename[:500], content_type=upload.content_type, file_size=len(content), sha256=digest, stage=stage[:50], content=content, uploaded_by=current_user.id)
        db.add(item)
        db.flush()
        saved.append({"id": item.id, "name": item.file_name, "sha256": digest, "duplicate": False})
    db.commit()
    return {"message": "Assessment evidence files saved.", "files": saved, "count": len(saved)}


@router.get("/{assessment_id}/workflow/evidence-files")
def list_assessment_evidence_files(assessment_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    assessment = _get_accessible(db, current_user, assessment_id)
    rows = db.query(AssessmentEvidenceFile).filter(AssessmentEvidenceFile.assessment_id == assessment.id).order_by(AssessmentEvidenceFile.created_at.desc()).all()
    return [{"id": x.id, "name": x.file_name, "content_type": x.content_type, "size": x.file_size, "sha256": x.sha256, "stage": x.stage, "created_at": x.created_at} for x in rows]


@router.get("/{assessment_id}/workflow/evidence-files/{file_id}")
def download_assessment_evidence_file(assessment_id: int, file_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    assessment = _get_accessible(db, current_user, assessment_id)
    item = db.query(AssessmentEvidenceFile).filter(AssessmentEvidenceFile.id == file_id, AssessmentEvidenceFile.assessment_id == assessment.id).first()
    if not item:
        raise HTTPException(404, "Evidence file not found.")
    return StreamingResponse(io.BytesIO(item.content), media_type=item.content_type or "application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{item.file_name.replace(chr(34), "")}"'})


@router.post("/{assessment_id}/workflow/evaluate")
async def evaluate_saved_assessment(
    assessment_id: int,
    evidence_files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Evaluate every control in the saved assessment scope; callers cannot submit a different control list."""
    assessment = _get_accessible(db, current_user, assessment_id)
    _require_editor(current_user)
    row = _workflow(db, assessment.id)
    controls = row.controls or []
    if not controls:
        raise HTTPException(409, "This assessment has no saved control scope. Complete Module 00 first.")
    if not evidence_files:
        raise HTTPException(400, "Upload at least one evidence file before running the assessment evaluation.")
    if len(evidence_files) > 30:
        raise HTTPException(400, "Maximum 30 evidence files are allowed per evaluation.")
    total_size = 0
    evidence_content = []
    for uploaded in evidence_files:
        if not uploaded.filename:
            continue
        content = await uploaded.read()
        if not content:
            continue
        if len(content) > 20 * 1024 * 1024:
            raise HTTPException(413, f"{uploaded.filename} exceeds the 20 MB file limit.")
        total_size += len(content)
        if total_size > 100 * 1024 * 1024:
            raise HTTPException(413, "Combined evidence upload exceeds 100 MB.")
        evidence_content.append((uploaded, content))
        uploaded.file.seek(0)
    if not evidence_content:
        raise HTTPException(400, "The uploaded evidence files were empty.")

    source_upload = StarletteUploadFile(
        filename=f"{assessment.assessment_code}_Saved_Controls.xlsx",
        file=_controls_workbook(assessment, controls),
    )
    from compliance_evaluator import evaluate_compliance
    result = await evaluate_compliance(
        evaluation_file=source_upload,
        evidence_files=[item[0] for item in evidence_content],
        evaluation_scope="all",
        selected_control_numbers="",
        module1_report=None,
        response_format="json",
    )
    if getattr(result, "status_code", 200) != 200:
        body = getattr(result, "body", b"")
        try:
            detail = json.loads(body.decode("utf-8")).get("detail", "Assessment evaluation failed.")
        except Exception:
            detail = "Assessment evaluation failed. Check backend logs."
        raise HTTPException(getattr(result, "status_code", 502), detail)
    try:
        result_payload = json.loads(result.body.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(502, "The evaluation engine returned an invalid response.") from exc

    filenames = []
    manifest = list(row.evidence_records or [])
    for uploaded, content in evidence_content:
        digest = hashlib.sha256(content).hexdigest()
        filenames.append(uploaded.filename)
        existing = db.query(AssessmentEvidenceFile).filter(
            AssessmentEvidenceFile.assessment_id == assessment.id,
            AssessmentEvidenceFile.sha256 == digest,
        ).first()
        if not existing:
            db.add(AssessmentEvidenceFile(
                assessment_id=assessment.id,
                file_name=uploaded.filename[:500],
                content_type=uploaded.content_type,
                file_size=len(content),
                sha256=digest,
                stage="compliance_evaluation",
                content=content,
                uploaded_by=current_user.id,
            ))
        manifest.append({"name": uploaded.filename, "stage": "compliance_evaluation", "uploaded_by": current_user.id, "uploaded_at": _now(), "sha256": digest})
    run = {
        "run_number": len(row.evaluation_runs or []) + 1,
        "scope_version": row.scope_version,
        "status": "ai_completed",
        "entity": result_payload.get("entity"),
        "framework_version": result_payload.get("version"),
        "controls": controls,
        "results": result_payload.get("results") or [],
        "evidence_files": filenames,
        "created_by": current_user.id,
        "created_at": _now(),
    }
    row.evidence_records = manifest
    row.evaluation_runs = list(row.evaluation_runs or []) + [run]
    assessment.status = "under_review"
    db.commit()
    return {
        "message": "AI evaluation completed for the saved assessment controls.",
        "assessment_id": assessment.id,
        "run_number": run["run_number"],
        "scope_version": row.scope_version,
        "control_count": len(controls),
        "controls": controls,
        "results": run["results"],
        "evidence_files": filenames,
        "entity": run["entity"],
        "framework_version": run["framework_version"],
    }


@router.put("/{assessment_id}/workflow/evaluations/latest")
def update_latest_evaluation(
    assessment_id: int,
    payload: EvaluationUpdatePayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Persist analyst edits and optional human review without overwriting prior evaluation runs."""
    assessment = _get_accessible(db, current_user, assessment_id)
    roles = get_user_role_names(current_user)
    reviewer_allowed = "reviewer" in roles and assessment.assigned_reviewer_id == current_user.id
    if not is_platform_admin(current_user) and not roles.intersection({"grc_manager", "grc_analyst"}) and not reviewer_allowed:
        raise HTTPException(403, "Only an assessment analyst, manager, assigned reviewer or platform admin can save evaluation review changes.")
    row = _workflow(db, assessment.id)
    runs = list(row.evaluation_runs or [])
    if not runs:
        raise HTTPException(409, "Run the AI evaluation before saving review changes.")
    known = {str(control.get("control", "")).casefold() for control in (row.controls or [])}
    submitted = {str(item.get("control", "")).casefold() for item in payload.results if isinstance(item, dict)}
    unknown = sorted(x for x in submitted if x and x not in known)
    if unknown:
        raise HTTPException(422, "Review contains controls outside this assessment: " + ", ".join(unknown[:20]))
    if not submitted:
        raise HTTPException(422, "At least one control result is required.")
    latest = dict(runs[-1])
    latest["results"] = payload.results
    latest["status"] = payload.status if payload.status in {"ai_completed", "approved", "human_reviewed"} else "approved"
    latest["reviewed_by"] = current_user.id
    latest["reviewed_at"] = _now()
    runs[-1] = latest
    row.evaluation_runs = runs
    db.commit()
    return {"message": "Latest evaluation review saved.", "run_number": latest.get("run_number"), "status": latest["status"]}


@router.post("/{assessment_id}/workflow/evaluations")
def save_evaluation_run(assessment_id: int, payload: EvaluationPayload, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    assessment = _get_accessible(db, current_user, assessment_id)
    _require_editor(current_user)
    row = _workflow(db, assessment.id)
    if not row.controls:
        raise HTTPException(409, "This assessment has no saved control scope. Save controls in Module 00 first.")
    known = {str(control.get("control", "")).casefold() for control in (row.controls or [])}
    result_controls = {str(item.get("control", "")).casefold() for item in payload.results if isinstance(item, dict)}
    unknown = sorted(value for value in result_controls if value and value not in known)
    if unknown:
        raise HTTPException(422, "Evaluation results contain controls outside this assessment: " + ", ".join(unknown[:20]))
    run = {
        "run_number": len(row.evaluation_runs or []) + 1,
        "scope_version": row.scope_version,
        "status": payload.status,
        "entity": payload.entity,
        "framework_version": payload.version,
        "controls": row.controls,
        "results": payload.results,
        "evidence_files": payload.evidence_files,
        "created_by": current_user.id,
        "created_at": _now(),
    }
    row.evaluation_runs = (row.evaluation_runs or []) + [run]
    db.commit()
    return {"message": "Evaluation run saved.", "run_number": run["run_number"], "scope_version": row.scope_version}


@router.post("/{assessment_id}/workflow/improvement-plan/import")
async def import_improvement_plan(assessment_id: int, workbook: UploadFile = File(...), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    assessment = _get_accessible(db, current_user, assessment_id)
    _require_editor(current_user)
    if not workbook.filename or not workbook.filename.lower().endswith(".xlsx"):
        raise HTTPException(400, "Upload a valid .xlsx improvement workbook.")
    content = await workbook.read()
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(413, "Workbook exceeds 20 MB.")
    try:
        wb = load_workbook(io.BytesIO(content), data_only=True)
        ws = wb.active
        header_row = None
        headers = {}
        for r in range(1, min(ws.max_row, 15) + 1):
            values = {str(cell.value or "").strip().lower(): cell.column for cell in ws[r] if cell.value is not None}
            if any("control number" in k or k in {"control", "control id"} for k in values):
                header_row, headers = r, values
                break
        if not header_row:
            raise ValueError("Could not find a Control Number column in the workbook.")
        def find(*aliases):
            for key, col in headers.items():
                if any(alias in key for alias in aliases):
                    return col
            return None
        control_col = find("control number", "control id", "control")
        plan_col = find("improvement plan", "action plan")
        deadline_col = find("target deadline", "deadline", "due date")
        remarks_col = find("client remarks", "client response", "remarks")
        incoming = []
        for values in ws.iter_rows(min_row=header_row + 1, values_only=True):
            number = str(values[control_col - 1] or "").strip() if control_col else ""
            if not number:
                continue
            incoming.append({"control": number, "improvement_plan": str(values[plan_col - 1] or "").strip() if plan_col else "", "deadline": str(values[deadline_col - 1] or "").strip() if deadline_col else "", "client_remarks": str(values[remarks_col - 1] or "").strip() if remarks_col else ""})
    except Exception as exc:
        raise HTTPException(422, f"Could not read improvement workbook: {exc}") from exc
    row = _workflow(db, assessment.id)
    known = {str(c.get("control", "")).casefold() for c in (row.controls or [])}
    unknown = [x["control"] for x in incoming if x["control"].casefold() not in known]
    if unknown:
        raise HTTPException(422, "Workbook contains controls outside this assessment: " + ", ".join(unknown[:20]))
    plan_version = len(row.improvement_plans or []) + 1
    record = {"version": plan_version, "scope_version": row.scope_version, "uploaded_by": current_user.id, "uploaded_at": _now(), "filename": workbook.filename, "items": incoming}
    row.improvement_plans = (row.improvement_plans or []) + [record]
    db.commit()
    return {"message": "Client improvement plan imported.", "version": plan_version, "items_imported": len(incoming), "items": incoming}


@router.post("/{assessment_id}/workflow/client-evaluation.xlsx")
def export_client_evaluation(assessment_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    assessment = _get_accessible(db, current_user, assessment_id)
    row = _workflow(db, assessment.id)
    if not row.evaluation_runs:
        raise HTTPException(409, "Run and save an evaluation before exporting the client evaluation workbook.")
    latest = row.evaluation_runs[-1]
    controls = row.controls or latest.get("controls") or []
    results = {str(x.get("control", "")).casefold(): x for x in (latest.get("results") or []) if isinstance(x, dict)}
    plan_items = {}
    if row.improvement_plans:
        for item in (row.improvement_plans[-1].get("items") or []):
            plan_items[str(item.get("control", "")).casefold()] = item
    from models import Organization, Subsidiary
    from models.organization_region import OrganizationRegion
    organization = db.query(Organization).filter(Organization.id == assessment.organization_id).first()
    subsidiary = db.query(Subsidiary).filter(Subsidiary.id == assessment.subsidiary_id).first() if assessment.subsidiary_id else None
    region = db.query(OrganizationRegion).filter(OrganizationRegion.id == assessment.region_id).first() if assessment.region_id else None
    wb = Workbook()
    ws = wb.active
    ws.title = "Evaluation & Improvement"
    ws.append(["Assessment Code", assessment.assessment_code])
    ws.append(["Assessment", assessment.assessment_name])
    ws.append(["Organization", organization.name if organization else str(assessment.organization_id)])
    ws.append(["Region", region.region_name if region else "Not specified"])
    ws.append(["Subsidiary", subsidiary.name if subsidiary else "Organization-wide"])
    ws.append(["Scope Version", latest.get("scope_version", row.scope_version)])
    ws.append(["Evaluation Run", latest.get("run_number")])
    ws.append([])
    ws.append(["Control Number", "Control Name", "Control Requirement", "Control Operation", "Control Rule", "Rule Status", "Operation Status", "AI Evaluation Summary", "Evidence References", "Improvement Required", "Client Improvement Plan", "Target Deadline", "Client Remarks"])
    for control in controls:
        number = str(control.get("control") or control.get("control_number") or "")
        result = results.get(number.casefold(), {})
        rule = result.get("rule") if isinstance(result.get("rule"), dict) else {}
        operation = result.get("operation") if isinstance(result.get("operation"), dict) else {}
        points = (rule.get("points") or []) + (operation.get("points") or [])
        summary = "\n".join(str(p.get("comment", "")) for p in points if p.get("comment")) or str(result.get("review_notes") or "")
        refs = sorted({str(ref.get("filename")) for p in points for ref in (p.get("references") or []) if isinstance(ref, dict) and ref.get("filename")})
        statuses = [str(rule.get("status") or ""), str(operation.get("status") or "")]
        if any(s.upper() in {"NOT CONFIRMED", "PARTIALLY CONFIRMED", "HUMAN REVIEW REQUIRED"} for s in statuses):
            improvement_required = "Yes"
        elif len(statuses) == 2 and all(s.upper() == "CONFIRMED" for s in statuses):
            improvement_required = "No"
        else:
            improvement_required = "Pending"
        plan = plan_items.get(number.casefold(), {})
        ws.append([number, control.get("title") or control.get("control_name"), control.get("requirement") or control.get("rule"), control.get("operation"), control.get("rule"), statuses[0], statuses[1], summary, "; ".join(refs), improvement_required, plan.get("improvement_plan", ""), plan.get("deadline", ""), plan.get("client_remarks", "")])
    ws.freeze_panes = "A10"
    ws.auto_filter.ref = f"A9:M{ws.max_row}"
    for cell in ws[9]:
        cell.font = cell.font.copy(bold=True)
    for col, width in {"A":18,"B":34,"C":55,"D":45,"E":45,"F":22,"G":22,"H":65,"I":38,"J":20,"K":55,"L":20,"M":45}.items():
        ws.column_dimensions[col].width = width
    stream = io.BytesIO(); wb.save(stream); stream.seek(0)
    filename = f"{assessment.assessment_code}_Client_Evaluation_Improvement_V{row.scope_version}.xlsx"
    return StreamingResponse(stream, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/{assessment_id}/workflow/reevaluate")
async def reevaluate_full_assessment(
    assessment_id: int,
    evidence_files: list[UploadFile] = File(default=[]),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Re-run AI evaluation for the complete saved assessment control scope."""
    assessment = _get_accessible(db, current_user, assessment_id)
    _require_editor(current_user)
    row = _workflow(db, assessment.id)
    if not row.controls:
        raise HTTPException(409, "This assessment has no saved control scope. Save controls in Module 00 first.")
    if not evidence_files:
        raise HTTPException(400, "Upload the client's new or updated evidence before re-evaluation.")
    evidence_payloads = []
    total_size = 0
    for uploaded in evidence_files:
        content = await uploaded.read()
        total_size += len(content)
        if len(content) > 20 * 1024 * 1024 or total_size > 100 * 1024 * 1024:
            raise HTTPException(413, "Re-evaluation evidence exceeds the configured upload limits.")
        evidence_payloads.append((uploaded, content))
        uploaded.file.seek(0)

    wb = Workbook()
    ws = wb.active
    ws.title = "Evaluation Controls"
    ws.append(["Framework Version", "Control Number", "Rule Requirement", "Operation Requirement", "Criticality"])
    for control in row.controls:
        ws.append([
            str(control.get("framework_version") or assessment.framework_version_id),
            str(control.get("control") or ""),
            str(control.get("rule") or control.get("requirement") or ""),
            str(control.get("operation") or ""),
            str(control.get("criticality") or "medium"),
        ])
    stream = io.BytesIO(); wb.save(stream); stream.seek(0)

    from starlette.datastructures import UploadFile as StarletteUploadFile
    from compliance_evaluator import evaluate_compliance
    source_upload = StarletteUploadFile(filename="Saved_Assessment_Controls.xlsx", file=io.BytesIO(stream.getvalue()))
    result = await evaluate_compliance(
        evaluation_file=source_upload,
        evidence_files=evidence_files,
        evaluation_scope="all",
        selected_control_numbers="",
        module1_report=None,
        response_format="json",
    )
    if getattr(result, "status_code", 200) != 200:
        body = getattr(result, "body", b"")
        try:
            detail = json.loads(body.decode("utf-8")).get("detail", "Re-evaluation failed.")
        except Exception:
            detail = "Re-evaluation failed. Check backend logs."
        raise HTTPException(getattr(result, "status_code", 502), detail)
    payload = json.loads(result.body.decode("utf-8"))
    filenames = [x.filename for x in evidence_files if x.filename]
    run = {
        "run_number": len(row.evaluation_runs or []) + 1,
        "scope_version": row.scope_version,
        "status": "reevaluated",
        "entity": payload.get("entity"),
        "framework_version": payload.get("version"),
        "controls": row.controls,
        "results": payload.get("results") or [],
        "evidence_files": filenames,
        "created_by": current_user.id,
        "created_at": _now(),
    }
    row.evaluation_runs = (row.evaluation_runs or []) + [run]
    manifest = row.evidence_records or []
    for uploaded, content in evidence_payloads:
        if uploaded.filename:
            digest = hashlib.sha256(content).hexdigest()
            manifest.append({"name": uploaded.filename, "stage": "reevaluation", "uploaded_by": current_user.id, "uploaded_at": _now(), "sha256": digest})
            existing = db.query(AssessmentEvidenceFile).filter(AssessmentEvidenceFile.assessment_id == assessment.id, AssessmentEvidenceFile.sha256 == digest).first()
            if not existing:
                db.add(AssessmentEvidenceFile(assessment_id=assessment.id, file_name=uploaded.filename[:500], content_type=uploaded.content_type, file_size=len(content), sha256=digest, stage="reevaluation", content=content, uploaded_by=current_user.id))
    row.evidence_records = manifest
    db.commit()
    return {"message": "Full assessment re-evaluation completed and saved.", "run_number": run["run_number"], "scope_version": row.scope_version, "control_count": len(row.controls), "controls": row.controls, "results": run["results"], "evidence_files": filenames}
